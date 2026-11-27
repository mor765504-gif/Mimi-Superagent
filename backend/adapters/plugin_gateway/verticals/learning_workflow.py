"""Learning P0 MCP-First Vertical Workflow, Concept Mastery Evidence & Tutor Stances (V17P-W11 / V17M-W09).

Provides:
- Validated first-party `PluginDescriptor` (`source_kind="first_party"`, `runtime_kind="mcp"`)
- Pluggable `TutorBackend`:
  * `OpenAICompatibleTutorBackend` (`mode="live_model"`) calling a real HTTP OpenAI-compatible
    MGRS/model endpoint when host credentials/endpoint are configured
  * `LocalFixtureTutorBackend` (`mode="local_fixture"`) dynamically extracting outline, verbatim
    source-linked line citations, questions, and rubric evaluations from the REAL source text
    (NEVER hardcoded preset answers, and NEVER claiming `live_model_verified=True`!)
- Honest reading vs mastery semantics (V17M-W09 / SEAM S6):
  * `build_lesson` NEVER automatically marks material as read (`mark_read=False` by default;
    `read=False` until explicit user read confirmation or verified reading evidence)
  * `submit_answer` tracks concept/section-level mastery bound to
    `(concept_id, material_hash, outline_revision, question_id, actual_answer, citation_evidence, independent_check)`
    and answering one concept/question NEVER marks an entire lesson/session as `mastered`
  * Material changes, outline edits, or later wrong/counter-evidence invalidate affected concept
    mastery (`needs_recheck`) while preserving full append-only historical attempt records
- Adaptive stuck-pivot grounded in W10 `deploy/hermes/plugins/mimi_tavern/mode_policy.py` (`study` mode):
  * Deterministic escalation (`hint` -> `explanation` + `worked_example` -> `direct_answer_and_walkthrough`
    -> fresh `independent_application` check) with zero extra per-turn LLM classifier calls
- Durable session persistence strictly under `PluginStoreLayout.domain_dir_for("mimi.vertical.learning")`
- `LearningWorkflowSession` + `mount_learning_mcp_session` driving the real stdio MCP server
  via `CanonicalMcpManager` (W05) + `HostAuthorityAdapter` (W07)
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import copy
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Protocol
from urllib import error as urllib_error
from urllib import request as urllib_request
from urllib.parse import urlsplit

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from deploy.hermes.plugins.mimi_tavern import mode_policy as w10_mode_policy  # noqa: E402

from adapters.plugin_gateway.contracts import (  # noqa: E402
    CONTRACT_VERSION,
    CapabilityDeclaration,
    CapabilityGrant,
    HostIdentityRef,
    MIMI_UI_CONTRACT,
    PluginCapabilityBinding,
    PluginContractError,
    PluginDescriptor,
    PluginInvocationResult,
    PluginUiEvent,
    SourceRef,
    validate_plugin_descriptor,
)
from adapters.plugin_gateway.contracts.errors import sanitize_error_message  # noqa: E402
from adapters.plugin_gateway.mcp import (  # noqa: E402
    CanonicalMcpManager,
    McpInvocationContext,
    McpServerConfig,
    OwnerKey,
)
from adapters.plugin_gateway.security import HostAuthorityAdapter  # noqa: E402

from .blueprint_workflow import extract_mcp_structured_payload  # noqa: E402
from .storage import (  # noqa: E402
    DomainStateStore,
    compute_material_fingerprint,
    sha256_bytes,
    sha256_file,
    utc_now_iso,
    validate_safe_key,
)

LEARNING_PLUGIN_ID = "mimi.vertical.learning"
LEARNING_VERSION = "1.0.0"
LEARNING_PROVIDER_ID = "mcp-first-party"
LEARNING_SERVER_ID = "mimi-vertical-learning"
LEARNING_SERVER_SCRIPT = Path(__file__).resolve().with_name("learning_mcp_server.py")
LEARNING_SESSION_SCHEMA_VERSION = "v17m-learning-session/2"

MAX_SOURCE_TEXT_BYTES = 1024 * 1024
_STOPWORDS = frozenset((
    "the", "and", "for", "with", "that", "this", "from", "into", "are", "was", "were",
    "has", "have", "had", "not", "but", "can", "will", "must", "only", "when", "where",
    "which", "what", "who", "why", "how", "each", "every", "both", "all", "any", "its",
    "their", "they", "them", "our", "your", "you", "does", "did", "done", "use", "using",
    "used", "also", "such", "than", "then", "more", "most", "very", "over", "under",
    "between", "through", "about", "after", "before", "during", "without", "within",
    "should", "could", "would", "may", "might", "been", "being", "other", "these", "those",
))
_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{2,}")
_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_CONCEPT_SLUG_RE = re.compile(r"[^a-z0-9_-]+")
_STRICT_CONFUSION_OR_HELP_RE = re.compile(
    r"(?:"
    r"不懂|不明白|没听懂|没懂|听不懂|不太懂|搞不懂|卡住|卡壳|不会做|没思路|"
    r"能直接讲|直接告诉我|直接解释|直接给答案|给个例子|举个例子|举例说明|换种方式|提示一下|给点提示|"
    r"\bdon'?t\s+understand\b|\bdo\s+not\s+understand\b|\bconfused\b|\bstuck\b|"
    r"\bworked\s+example\b|\bgive\s+(?:me\s+)?an?\s+example\b|"
    r"\bjust\s+tell\s+me\b|\bdirect\s+answer\b|\bgive\s+(?:me\s+)?a\s+hint\b|"
    r"\bshow\s+(?:me\s+)?how\b|\bwalk\s+me\s+through\b|"
    r"\bplease\s+explain\b|\bcan\s+you\s+explain\b|\bcould\s+you\s+explain\b|\bexplain\s+(?:this|it|how)\b|"
    r"\bno\s+idea\b|\bi\s+give\s+up\b"
    r")",
    re.I,
)


def _is_confusion_or_help_request(text: str | None) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    return bool(
        w10_mode_policy.detect_explanation_or_stuck_cue(s)
        and _STRICT_CONFUSION_OR_HELP_RE.search(s)
    )


_STRICT_PUSHBACK_RE = re.compile(
    r"(?:"
    r"不接受|别用这[套个种]|不要.*分类|别给我分类|别贴标签|换个方向|换方向|"
    r"撤回|不是这个意思|别按这个框架|别问了|不用模板|别强加|跳过这[题个道]|"
    r"\bdon'?t\s+accept\b|\bdo\s+not\s+accept\b|\bwrong\s+taxonomy\b|\bnot\s+your\s+taxonomy\b|"
    r"\bdifferent\s+direction\b|\bdrop\s+that\b|\bstop\s+asking\b|\bno\s+checklist\b|"
    r"\bskip\s+(?:this|the\s+question|it)\b|\bi\s+reject\b|\breject\s+(?:this|your)\b"
    r")",
    re.I,
)


def _is_conversational_pushback(text: str | None) -> bool:
    """Detect user pushback against tutor framing without false-triggering on domain verbs like 'reject'."""
    s = (text or "").strip()
    if not s:
        return False
    return bool(
        w10_mode_policy.detect_pushback_cue(s)
        and _STRICT_PUSHBACK_RE.search(s)
    )


def _is_verified_read_evidence(read_evidence: Any) -> bool:
    if not isinstance(read_evidence, Mapping) or not read_evidence:
        return False
    if read_evidence.get("confirmed") is False or read_evidence.get("verified") is False:
        return False
    if read_evidence.get("confirmed") is True or read_evidence.get("verified") is True:
        return True
    if isinstance(read_evidence.get("confirmed_by"), str) and read_evidence["confirmed_by"].strip():
        return True
    if isinstance(read_evidence.get("evidence_type"), str) and read_evidence["evidence_type"].strip():
        return True
    return False


def _slugify_concept(term: str) -> str:
    cleaned = _CONCEPT_SLUG_RE.sub("-", term.strip().lower()).strip("-")
    return cleaned[:48] or "core"


def _stem_token(term: str) -> str:
    low = term.strip().lower()
    if len(low) > 4 and low.endswith("s") and not low.endswith("ss"):
        return low[:-1]
    return low


def _derive_section_concepts(
    section: Mapping[str, Any],
    lesson: Mapping[str, Any] | None = None,
    *,
    max_concepts: int = 2,
) -> list[tuple[str, str]]:
    """Derive stable, distinct `(concept_id, label)` pairs for a section."""
    sec_id = str(section.get("section_id") or "sec-1")
    raw_terms: list[str] = []
    for src_key in ("key_terms",):
        vals = section.get(src_key)
        if isinstance(vals, Sequence) and not isinstance(vals, (str, bytes)):
            raw_terms.extend(str(v).strip() for v in vals if str(v).strip())
    if isinstance(lesson, Mapping):
        l_terms = lesson.get("key_concepts")
        if isinstance(l_terms, Sequence) and not isinstance(l_terms, (str, bytes)):
            raw_terms.extend(str(v).strip() for v in l_terms if str(v).strip())
    if len(raw_terms) < max_concepts:
        fallback_text = f"{section.get('title') or ''} {section.get('summary') or ''}"
        raw_terms.extend(_extract_informative_terms(fallback_text, limit=max_concepts * 3))

    chosen: list[tuple[str, str]] = []
    seen_stems: set[str] = set()
    seen_ids: set[str] = set()
    for term in raw_terms:
        low = term.strip().lower()
        if not low or low in _STOPWORDS or low.isdigit():
            continue
        stem = _stem_token(low)
        if stem in seen_stems:
            continue
        cid = f"{sec_id}:{_slugify_concept(low)}"
        if cid in seen_ids:
            continue
        seen_stems.add(stem)
        seen_ids.add(cid)
        chosen.append((cid, term.strip()))
        if len(chosen) >= max_concepts:
            break

    if not chosen:
        title = str(section.get("title") or sec_id).strip()
        chosen.append((f"{sec_id}:core", title))
    return chosen


def learning_tool_definitions() -> list[dict[str, Any]]:
    """Canonical MCP tool definitions shared by descriptor and stdio MCP server."""
    return [
        {
            "name": "learning_create_outline",
            "description": "Create a persisted course outline directly from authorized source text file(s).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "session_id": {"type": "string"},
                    "source_paths": {"type": "array", "items": {"type": "string"}},
                    "title": {"type": "string"},
                    "turn_context": {"type": "object"},
                },
                "required": ["session_id", "source_paths"],
            },
        },
        {
            "name": "learning_edit_outline",
            "description": (
                "Edit a persisted course outline (rename, reorder, add, remove, or replace sections). "
                "Invalidates affected concept mastery to needs_recheck while preserving history."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "session_id": {"type": "string"},
                    "sections": {"type": "array"},
                    "rename": {"type": "object"},
                    "reorder": {"type": "array", "items": {"type": "string"}},
                    "add_section": {"type": "object"},
                    "remove_section_id": {"type": "string"},
                },
                "required": ["session_id"],
            },
        },
        {
            "name": "learning_build_lesson",
            "description": (
                "Build a source-linked lesson referencing exact 1-based line numbers and verbatim quotes. "
                "NEVER automatically marks material as read (mark_read defaults to false; requires explicit "
                "user read confirmation or verified read_evidence) and NEVER marks material as mastered."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "session_id": {"type": "string"},
                    "section_id": {"type": "string"},
                    "mark_read": {"type": "boolean", "default": False},
                    "read_confirmed": {"type": "boolean", "default": False},
                    "read_evidence": {"type": "object"},
                    "turn_context": {"type": "object"},
                },
                "required": ["session_id"],
            },
        },
        {
            "name": "learning_ask_question",
            "description": (
                "Generate and persist a concept-targeted, source-linked assessment question and rubric, "
                "or pivot via W10 study mode policy to hint/explanation/worked_example when stuck."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "session_id": {"type": "string"},
                    "section_id": {"type": "string"},
                    "concept_id": {"type": "string"},
                    "check_kind": {"type": "string"},
                    "user_message": {"type": "string"},
                    "mode": {"type": "string"},
                    "turn_context": {"type": "object"},
                },
                "required": ["session_id"],
            },
        },
        {
            "name": "learning_submit_answer",
            "description": (
                "Evaluate a user's submitted answer against the source-linked rubric for a bound concept. "
                "Tracks concept-level mastery bound to (concept_id, material_hash, outline_revision, "
                "question_id, actual_answer, citation_evidence, independent_check); answering one concept "
                "NEVER marks the entire lesson/session as mastered, and wrong/stuck responses pivot via "
                "W10 study mode policy."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "session_id": {"type": "string"},
                    "question_id": {"type": "string"},
                    "answer": {"type": "string"},
                    "independent_check": {"type": "boolean"},
                    "mode": {"type": "string"},
                    "turn_context": {"type": "object"},
                },
                "required": ["session_id", "question_id", "answer"],
            },
        },
        {
            "name": "learning_get_progress",
            "description": (
                "Read persisted course outline, lesson citations, reading/concept/section mastery status, "
                "material revision reconciliation, and assessment history from disk."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "session_id": {"type": "string"},
                },
                "required": ["session_id"],
            },
        },
    ]


def build_learning_plugin_descriptor() -> PluginDescriptor:
    """Build and validate the first-party MCP PluginDescriptor for Learning P0."""
    digest = f"sha256:{sha256_file(LEARNING_SERVER_SCRIPT)}" if LEARNING_SERVER_SCRIPT.is_file() else (
        f"sha256:{sha256_bytes(b'learning_mcp_server.py')}"
    )
    caps = tuple(
        CapabilityDeclaration(
            raw_name=tool["name"],
            kind="tool",
            input_schema=tool["inputSchema"],
            display_alias=f"learning.{tool['name']}",
            description=tool["description"],
            mutating=False,
        )
        for tool in learning_tool_definitions()
    )
    descriptor = PluginDescriptor(
        schema_version=CONTRACT_VERSION,
        plugin_id=LEARNING_PLUGIN_ID,
        version=LEARNING_VERSION,
        publisher="mimi-first-party",
        source_kind="first_party",
        source_ref=SourceRef(
            kind="first_party",
            digest=digest,
            path="adapters/plugin_gateway/verticals/learning_mcp_server.py",
        ),
        runtime_kind="mcp",
        platforms=("darwin", "linux"),
        capabilities=caps,
        required_grants=("tool.invoke", "fs.read"),
        required_host_features=("mcp.stdio",),
    )
    return validate_plugin_descriptor(descriptor.to_dict())


@dataclass(frozen=True)
class SourceDocument:
    """Loaded authorized source text document with 1-based line indexing."""

    source_id: str
    path: str
    name: str
    sha256: str
    lines: tuple[str, ...]

    def line_slice_text(self, line_start: int, line_end: int) -> str:
        if line_start < 1 or line_end < line_start or line_end > len(self.lines):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                f"Citation line range {line_start}..{line_end} out of bounds (1..{len(self.lines)})",
            )
        return "\n".join(self.lines[line_start - 1 : line_end])

    def verify_citation(self, line_start: int, line_end: int, quote: str) -> dict[str, Any]:
        actual = self.line_slice_text(line_start, line_end)
        clean_quote = quote.strip()
        if not clean_quote or clean_quote not in actual:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                f"Unverified or fabricated citation at {self.name}:{line_start}-{line_end}",
            )
        return {
            "source_id": self.source_id,
            "source_name": self.name,
            "line_start": line_start,
            "line_end": line_end,
            "quote": clean_quote,
            "source_sha256": self.sha256,
        }

    def numbered_text(self, *, max_lines: int = 200) -> str:
        rendered = [f"L{idx}: {line}" for idx, line in enumerate(self.lines[:max_lines], start=1)]
        return "\n".join(rendered)


def _extract_informative_terms(text: str, *, limit: int = 8) -> list[str]:
    counts: dict[str, int] = {}
    order: list[str] = []
    for m in _WORD_RE.finditer(text):
        tok = m.group(0).lower()
        if tok in _STOPWORDS or tok.isdigit():
            continue
        if tok not in counts:
            order.append(tok)
        counts[tok] = counts.get(tok, 0) + 1
    ranked = sorted(order, key=lambda w: (-counts[w], -len(w), order.index(w)))
    return ranked[:limit]


def _extract_sections_from_documents(docs: Sequence[SourceDocument]) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    sec_num = 0
    for doc in docs:
        headings: list[tuple[int, str]] = []
        for idx, line in enumerate(doc.lines, start=1):
            m = _MD_HEADING_RE.match(line)
            if m:
                headings.append((idx, m.group(2).strip()))

        if headings:
            for pos, (start_line, heading_title) in enumerate(headings):
                end_line = (headings[pos + 1][0] - 1) if pos + 1 < len(headings) else len(doc.lines)
                while end_line > start_line and not doc.lines[end_line - 1].strip():
                    end_line -= 1
                body_lines = [ln.strip() for ln in doc.lines[start_line : end_line] if ln.strip()]
                if not body_lines:
                    continue
                sec_num += 1
                body_text = " ".join(body_lines)
                sections.append({
                    "section_id": f"sec-{sec_num}",
                    "title": heading_title,
                    "source_id": doc.source_id,
                    "source_name": doc.name,
                    "line_start": start_line,
                    "line_end": end_line,
                    "summary": body_lines[0][:240],
                    "key_terms": _extract_informative_terms(heading_title + " " + body_text, limit=6),
                })
        else:
            # Partition non-markdown text by blank-line paragraphs
            para_start: int | None = None
            for idx, line in enumerate(doc.lines, start=1):
                if line.strip():
                    if para_start is None:
                        para_start = idx
                elif para_start is not None:
                    sec_num += 1
                    para_text = " ".join(l.strip() for l in doc.lines[para_start - 1 : idx - 1] if l.strip())
                    sections.append({
                        "section_id": f"sec-{sec_num}",
                        "title": f"{doc.name} (Lines {para_start}-{idx - 1})",
                        "source_id": doc.source_id,
                        "source_name": doc.name,
                        "line_start": para_start,
                        "line_end": idx - 1,
                        "summary": para_text[:240],
                        "key_terms": _extract_informative_terms(para_text, limit=6),
                    })
                    para_start = None
            if para_start is not None:
                sec_num += 1
                para_text = " ".join(l.strip() for l in doc.lines[para_start - 1 :] if l.strip())
                sections.append({
                    "section_id": f"sec-{sec_num}",
                    "title": f"{doc.name} (Lines {para_start}-{len(doc.lines)})",
                    "source_id": doc.source_id,
                    "source_name": doc.name,
                    "line_start": para_start,
                    "line_end": len(doc.lines),
                    "summary": para_text[:240],
                    "key_terms": _extract_informative_terms(para_text, limit=6),
                })

    if not sections and docs:
        doc = docs[0]
        full_text = " ".join(l.strip() for l in doc.lines if l.strip())
        sections.append({
            "section_id": "sec-1",
            "title": doc.name,
            "source_id": doc.source_id,
            "source_name": doc.name,
            "line_start": 1,
            "line_end": max(1, len(doc.lines)),
            "summary": full_text[:240],
            "key_terms": _extract_informative_terms(full_text, limit=6),
        })
    return sections


class TutorBackend(Protocol):
    mode: str
    live_model_verified: bool

    def metadata(self) -> dict[str, Any]: ...
    def create_outline(self, docs: Sequence[SourceDocument], *, title: str | None) -> dict[str, Any]: ...
    def build_lesson(self, docs: Sequence[SourceDocument], section: Mapping[str, Any]) -> dict[str, Any]: ...
    def ask_question(self, docs: Sequence[SourceDocument], lesson: Mapping[str, Any], **kwargs: Any) -> dict[str, Any]: ...
    def evaluate_answer(
        self,
        docs: Sequence[SourceDocument],
        question: Mapping[str, Any],
        answer: str,
    ) -> dict[str, Any]: ...


def _select_citations_for_concept(
    citations: Sequence[Mapping[str, Any]],
    concept_label: str | None,
) -> list[dict[str, Any]]:
    all_cites = [dict(c) for c in citations if isinstance(c, Mapping)]
    if not all_cites or not concept_label:
        return all_cites[:2]
    low = concept_label.strip().lower()
    stem = _stem_token(low)
    matched = [
        c for c in all_cites
        if low in str(c.get("quote") or "").lower() or (stem and stem in str(c.get("quote") or "").lower())
    ]
    if matched:
        rest = [c for c in all_cites if c not in matched]
        return (matched + rest)[:2]
    return all_cites[:2]


class LocalFixtureTutorBackend:
    """Honest local deterministic source-grounded tutor evaluator (`mode='local_fixture'`).

    NEVER fabricates live_model_verified=True and NEVER returns hardcoded answers ignoring source text.
    """

    mode = "local_fixture"
    live_model_verified = False

    def metadata(self) -> dict[str, Any]:
        return {
            "mode": "local_fixture",
            "live_model_verified": False,
            "provider": "local_deterministic_fixture",
            "requested_model": None,
            "observed_model": "UNKNOWN",
            "usage": "UNKNOWN",
        }

    def create_outline(self, docs: Sequence[SourceDocument], *, title: str | None) -> dict[str, Any]:
        sections = _extract_sections_from_documents(docs)
        inferred_title = title or (sections[0]["title"] if sections else docs[0].name)
        return {
            "title": inferred_title,
            "sections": sections,
            "tutor_metadata": self.metadata(),
        }

    def build_lesson(self, docs: Sequence[SourceDocument], section: Mapping[str, Any]) -> dict[str, Any]:
        doc_map = {d.source_id: d for d in docs}
        doc = doc_map.get(str(section.get("source_id"))) or docs[0]
        start = max(1, int(section.get("line_start", 1)))
        end = min(len(doc.lines), int(section.get("line_end", len(doc.lines))))
        if end < start:
            start, end = 1, len(doc.lines)

        citations: list[dict[str, Any]] = []
        fact_lines: list[str] = []
        for lineno in range(start, end + 1):
            raw_line = doc.lines[lineno - 1].strip()
            if not raw_line or _MD_HEADING_RE.match(raw_line):
                continue
            citations.append(doc.verify_citation(lineno, lineno, raw_line))
            fact_lines.append(raw_line)
            if len(citations) >= 4:
                break

        if not citations:
            fallback_line = doc.lines[start - 1].strip() or doc.lines[0].strip()
            citations.append(doc.verify_citation(start, start, fallback_line))
            fact_lines.append(fallback_line)

        combined_text = " ".join(fact_lines)
        key_concepts = _extract_informative_terms(str(section.get("title", "")) + " " + combined_text, limit=6)
        explanation = (
            f"Section '{section['title']}' from {doc.name} (lines {start}-{end}) establishes: "
            + " ".join(f'[L{c["line_start"]}] "{c["quote"]}"' for c in citations)
        )
        return {
            "section_id": section["section_id"],
            "title": section["title"],
            "source_id": doc.source_id,
            "source_name": doc.name,
            "line_start": start,
            "line_end": end,
            "explanation": explanation,
            "key_concepts": key_concepts,
            "citations": citations,
            "tutor_metadata": self.metadata(),
        }

    def ask_question(
        self,
        docs: Sequence[SourceDocument],
        lesson: Mapping[str, Any],
        *,
        concept_id: str | None = None,
        concept_label: str | None = None,
        check_kind: str = "understanding_check",
        attempt_variant: int = 0,
        policy_instructions: str | None = None,
    ) -> dict[str, Any]:
        del docs, policy_instructions
        citations = list(lesson.get("citations") or [])
        if not citations:
            raise PluginContractError("E_BAD_MANIFEST", "Cannot generate question without verified lesson citations")

        selected_cites = _select_citations_for_concept(citations, concept_label)
        primary = selected_cites[0]
        all_quotes = " ".join(str(c["quote"]) for c in selected_cites)
        extracted_terms = _extract_informative_terms(all_quotes, limit=4)
        if not extracted_terms:
            extracted_terms = _extract_informative_terms(str(lesson.get("title", "")), limit=2)

        key_terms: list[str] = []
        if concept_label:
            clean_label = concept_label.strip().lower()
            if clean_label and clean_label not in _STOPWORDS:
                key_terms.append(clean_label)
        for term in extracted_terms:
            if _stem_token(term) not in {_stem_token(t) for t in key_terms}:
                key_terms.append(term)
            if len(key_terms) >= 3:
                break
        if not key_terms:
            key_terms = extracted_terms[:3]

        rubric: list[dict[str, Any]] = []
        for idx, term in enumerate(key_terms, start=1):
            rubric.append({
                "criterion_id": f"crit-{idx}",
                "description": f"Accurately references source concept '{term}' from line {primary['line_start']}",
                "required_keyword": term,
                "source_line": primary["line_start"],
            })

        hash_seed = f"{lesson['section_id']}|{primary['line_start']}|{primary['quote']}"
        if concept_id or check_kind != "understanding_check" or attempt_variant > 0:
            hash_seed = f"{hash_seed}|{concept_id or ''}|{check_kind}|{attempt_variant}"
        qid = "q-" + hashlib.sha256(hash_seed.encode("utf-8")).hexdigest()[:12]

        focus = concept_label or lesson["title"]
        if check_kind == "independent_application":
            prompt = (
                f"Without looking back at the walkthrough, apply '{focus}' "
                f"({primary['source_name']} L{primary['line_start']}) to a new failure case in one concise explanation?"
            )
        elif concept_label:
            prompt = (
                f"In '{lesson['title']}' ({primary['source_name']} L{primary['line_start']}), "
                f"how does '{concept_label}' work according to the source text?"
            )
        else:
            prompt = (
                f"Based on '{lesson['title']}' ({primary['source_name']} line {primary['line_start']}), "
                f"explain the core rule or mechanism described in the source text and include the key concepts."
            )
        return {
            "question_id": qid,
            "section_id": lesson["section_id"],
            "concept_id": concept_id,
            "concept_label": concept_label,
            "check_kind": check_kind,
            "prompt": prompt,
            "source_citations": selected_cites,
            "rubric": rubric,
            "pass_threshold": 0.7,
            "tutor_metadata": self.metadata(),
        }

    def evaluate_answer(
        self,
        docs: Sequence[SourceDocument],
        question: Mapping[str, Any],
        answer: str,
    ) -> dict[str, Any]:
        del docs
        clean_answer = answer.strip()
        rubric = list(question.get("rubric") or [])
        if not rubric:
            raise PluginContractError("E_BAD_MANIFEST", "Question rubric is missing")
        threshold = float(question.get("pass_threshold", 0.7))

        if _is_confusion_or_help_request(clean_answer) or _is_conversational_pushback(clean_answer):
            return {
                "question_id": question["question_id"],
                "score": 0.0,
                "pass_threshold": threshold,
                "passed": False,
                "stuck_signal": True,
                "matched_criteria": [],
                "missing_criteria": [c["criterion_id"] for c in rubric],
                "feedback": "Learner signaled confusion or requested help; shifting from quizzing to source-grounded guidance.",
                "source_citations": list(question.get("source_citations") or []),
                "tutor_metadata": self.metadata(),
            }

        answer_tokens = set(re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]*", clean_answer.lower()))
        answer_stems = {_stem_token(tok) for tok in answer_tokens}
        lower_answer = clean_answer.lower()

        matched: list[dict[str, Any]] = []
        missing: list[dict[str, Any]] = []
        for crit in rubric:
            kw = str(crit.get("required_keyword") or "").lower()
            kw_stem = _stem_token(kw) if kw else ""
            hit = bool(kw) and (
                kw in answer_tokens
                or kw in lower_answer
                or (kw_stem and kw_stem in answer_stems)
            )
            if hit:
                matched.append(crit)
            else:
                missing.append(crit)

        score = round(len(matched) / len(rubric), 4)
        passed = len(clean_answer) >= 10 and score >= threshold
        feedback = (
            "Answer satisfies the source-linked rubric."
            if passed
            else (
                "Answer does not satisfy the source-linked rubric; missing key concepts: "
                + ", ".join(str(c["required_keyword"]) for c in missing)
            )
        )
        return {
            "question_id": question["question_id"],
            "score": score,
            "pass_threshold": threshold,
            "passed": passed,
            "stuck_signal": False,
            "matched_criteria": [c["criterion_id"] for c in matched],
            "missing_criteria": [c["criterion_id"] for c in missing],
            "feedback": feedback,
            "source_citations": list(question.get("source_citations") or []),
            "tutor_metadata": self.metadata(),
        }


class OpenAICompatibleTutorBackend:
    """Real HTTP OpenAI-compatible MGRS/model tutor backend (`mode='live_model'`).

    Verifies every returned citation against the real source document on disk (never permits
    fabricated line numbers or quotes) and records requested vs observed model & usage honestly.
    """

    mode = "live_model"
    live_model_verified = True

    def __init__(
        self,
        *,
        endpoint_url: str,
        model: str,
        api_key: str | None = None,
        timeout_s: float = 20.0,
    ) -> None:
        parsed = urlsplit(endpoint_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise PluginContractError("E_BAD_MANIFEST", "Tutor endpoint_url must be a valid HTTP(S) URL")
        if parsed.username is not None or parsed.password is not None:
            raise PluginContractError("E_BAD_MANIFEST", "Tutor endpoint_url must not contain embedded credentials")
        self.endpoint_url = endpoint_url
        self.requested_model = model
        self._api_key = api_key
        self.timeout_s = float(timeout_s)
        self._last_observed_model: str = "UNKNOWN"
        self._last_usage: Any = "UNKNOWN"

    def metadata(self) -> dict[str, Any]:
        return {
            "mode": "live_model",
            "live_model_verified": True,
            "provider_endpoint": sanitize_error_message(self.endpoint_url),
            "requested_model": self.requested_model,
            "observed_model": self._last_observed_model,
            "usage": self._last_usage,
        }

    def _call_chat_json(self, task_kind: str, system_prompt: str, user_payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps(
            {
                "model": self.requested_model,
                "temperature": 0.0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps({"task": task_kind, **user_payload}, ensure_ascii=False)},
                ],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        req = urllib_request.Request(self.endpoint_url, data=body, headers=headers, method="POST")
        try:
            with urllib_request.urlopen(req, timeout=self.timeout_s) as resp:
                raw_resp = resp.read().decode("utf-8")
        except urllib_error.HTTPError as exc:
            raise PluginContractError(
                "E_TRANSPORT_FAILURE",
                f"Tutor HTTP endpoint returned status {exc.code}",
            ) from exc
        except Exception as exc:
            raise PluginContractError(
                "E_TRANSPORT_FAILURE",
                f"Tutor HTTP request failed: {sanitize_error_message(str(exc))}",
            ) from exc

        parsed = json.loads(raw_resp)
        if not isinstance(parsed, dict):
            raise PluginContractError("E_BAD_MANIFEST", "Tutor HTTP response must be a JSON object")
        obs_model = parsed.get("model")
        self._last_observed_model = str(obs_model) if isinstance(obs_model, str) and obs_model.strip() else "UNKNOWN"
        usage = parsed.get("usage")
        self._last_usage = dict(usage) if isinstance(usage, Mapping) else "UNKNOWN"

        choices = parsed.get("choices")
        if not isinstance(choices, list) or not choices:
            raise PluginContractError("E_BAD_MANIFEST", "Tutor HTTP response missing choices")
        content = choices[0].get("message", {}).get("content")
        if isinstance(content, Mapping):
            return dict(content)
        if not isinstance(content, str) or not content.strip():
            raise PluginContractError("E_BAD_MANIFEST", "Tutor HTTP response missing message.content")
        result = json.loads(content)
        if not isinstance(result, dict):
            raise PluginContractError("E_BAD_MANIFEST", "Tutor model JSON output must be an object")
        return result

    def create_outline(self, docs: Sequence[SourceDocument], *, title: str | None) -> dict[str, Any]:
        raw = self._call_chat_json(
            "create_outline",
            "Create a JSON course outline grounded strictly in the provided numbered source lines.",
            {
                "title": title,
                "documents": [
                    {"source_id": d.source_id, "name": d.name, "numbered_text": d.numbered_text()}
                    for d in docs
                ],
            },
        )
        sections = raw.get("sections")
        if not isinstance(sections, list) or not sections:
            raise PluginContractError("E_BAD_MANIFEST", "Tutor outline response missing sections")
        return {
            "title": str(raw.get("title") or title or docs[0].name),
            "sections": sections,
            "tutor_metadata": self.metadata(),
        }

    def build_lesson(self, docs: Sequence[SourceDocument], section: Mapping[str, Any]) -> dict[str, Any]:
        doc_map = {d.source_id: d for d in docs}
        doc = doc_map.get(str(section.get("source_id"))) or docs[0]
        raw = self._call_chat_json(
            "build_lesson",
            "Build a JSON lesson citing exact 1-based line_start, line_end, and verbatim quotes from the source text.",
            {
                "section": dict(section),
                "source_id": doc.source_id,
                "source_name": doc.name,
                "numbered_text": doc.numbered_text(),
            },
        )
        raw_citations = raw.get("citations")
        if not isinstance(raw_citations, list) or not raw_citations:
            raise PluginContractError("E_BAD_MANIFEST", "Tutor lesson must include verified source citations")
        verified = [
            doc.verify_citation(int(c["line_start"]), int(c["line_end"]), str(c["quote"]))
            for c in raw_citations
        ]
        return {
            "section_id": section["section_id"],
            "title": str(raw.get("title") or section["title"]),
            "source_id": doc.source_id,
            "source_name": doc.name,
            "line_start": int(section.get("line_start", 1)),
            "line_end": int(section.get("line_end", len(doc.lines))),
            "explanation": str(raw.get("explanation") or ""),
            "key_concepts": list(raw.get("key_concepts") or []),
            "citations": verified,
            "tutor_metadata": self.metadata(),
        }

    def ask_question(
        self,
        docs: Sequence[SourceDocument],
        lesson: Mapping[str, Any],
        *,
        concept_id: str | None = None,
        concept_label: str | None = None,
        check_kind: str = "understanding_check",
        attempt_variant: int = 0,
        policy_instructions: str | None = None,
    ) -> dict[str, Any]:
        doc_map = {d.source_id: d for d in docs}
        doc = doc_map.get(str(lesson.get("source_id"))) or docs[0]
        payload: dict[str, Any] = {
            "lesson": dict(lesson),
            "numbered_text": doc.numbered_text(),
        }
        if concept_id:
            payload["concept_id"] = concept_id
        if concept_label:
            payload["concept_label"] = concept_label
        if check_kind != "understanding_check":
            payload["check_kind"] = check_kind
        if attempt_variant > 0:
            payload["attempt_variant"] = attempt_variant
        system_prompt = "Produce one source-linked assessment question and rubric in JSON."
        if policy_instructions:
            system_prompt = f"{system_prompt}\n{policy_instructions}"
        raw = self._call_chat_json("ask_question", system_prompt, payload)
        verified_cites = [
            doc.verify_citation(int(c["line_start"]), int(c["line_end"]), str(c["quote"]))
            for c in (raw.get("source_citations") or lesson.get("citations") or [])
        ]
        if not verified_cites:
            raise PluginContractError("E_BAD_MANIFEST", "Assessment question must cite verified source lines")
        return {
            "question_id": str(raw.get("question_id") or f"q-live-{sha256_bytes(str(raw.get('prompt')).encode())[:10]}"),
            "section_id": lesson["section_id"],
            "concept_id": concept_id,
            "concept_label": concept_label,
            "check_kind": check_kind,
            "prompt": str(raw.get("prompt") or ""),
            "source_citations": verified_cites,
            "rubric": list(raw.get("rubric") or []),
            "pass_threshold": float(raw.get("pass_threshold", 0.7)),
            "tutor_metadata": self.metadata(),
        }

    def evaluate_answer(
        self,
        docs: Sequence[SourceDocument],
        question: Mapping[str, Any],
        answer: str,
    ) -> dict[str, Any]:
        del docs
        raw = self._call_chat_json(
            "evaluate_answer",
            "Grade the user's answer strictly against the source-linked rubric and return JSON with score and passed.",
            {
                "question": dict(question),
                "answer": answer,
            },
        )
        score = float(raw.get("score", 0.0))
        threshold = float(question.get("pass_threshold", 0.7))
        passed = bool(raw.get("passed", False)) and score >= threshold
        return {
            "question_id": question["question_id"],
            "score": score,
            "pass_threshold": threshold,
            "passed": passed,
            "stuck_signal": False,
            "matched_criteria": list(raw.get("matched_criteria") or []),
            "missing_criteria": list(raw.get("missing_criteria") or []),
            "feedback": str(raw.get("feedback") or ""),
            "source_citations": list(question.get("source_citations") or []),
            "tutor_metadata": self.metadata(),
        }


def build_study_tutor_guidance(
    *,
    mode: str | None = "study",
    stuck_count: int = 0,
    user_text: str | None = None,
    turn_context: Mapping[str, Any] | None = None,
    prior_questions: Sequence[str] = (),
    lesson: Mapping[str, Any] | None = None,
    concept: Mapping[str, Any] | None = None,
    question: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministically build W10-governed study tutor stance and source-grounded scaffolding.

    Zero extra per-turn LLM calls (`extra_llm_calls == 0`), zero permission elevation,
    and zero `mimi-air` spawning.
    """
    incoming = {"mode": mode} if mode is not None else None
    effective_mode = w10_mode_policy.extract_turn_mode(turn_context, incoming, fallback="study")
    policy_text = user_text
    if (
        policy_text
        and w10_mode_policy.detect_pushback_cue(policy_text)
        and not _is_conversational_pushback(policy_text)
    ):
        policy_text = None
    guidance = w10_mode_policy.build_mode_guidance(
        effective_mode,
        stuck_count=max(0, int(stuck_count or 0)),
        explicit_question=policy_text,
        turn_context=turn_context,
        prior_questions=prior_questions,
    )
    approach = str(guidance["approach"])
    escalation = dict(guidance["escalation"])

    cites: list[dict[str, Any]] = []
    if isinstance(question, Mapping) and question.get("source_citations"):
        cites = [dict(c) for c in question["source_citations"] if isinstance(c, Mapping)]
    elif isinstance(lesson, Mapping) and lesson.get("citations"):
        cites = _select_citations_for_concept(
            lesson["citations"],
            str(concept.get("label") or "") if isinstance(concept, Mapping) else None,
        )

    primary = cites[0] if cites else None
    concept_label = str(
        (concept.get("label") if isinstance(concept, Mapping) else None)
        or (lesson.get("title") if isinstance(lesson, Mapping) else None)
        or "this concept"
    )
    cite_ref = (
        f"{primary['source_name']} L{primary['line_start']}"
        if primary
        else "the authorized source text"
    )
    cite_quote = f'"{primary["quote"]}"' if primary and primary.get("quote") else ""

    hint_text: str | None = None
    reframe_text: str | None = None
    explanation_text: str | None = None
    worked_example_text: str | None = None
    direct_answer_text: str | None = None
    reveals_scaffold = False
    awaiting_indep = bool(concept.get("awaiting_independent_check")) if isinstance(concept, Mapping) else False

    if approach == "acknowledge_and_pivot":
        tutor_stance = "acknowledge_and_pivot"
        next_step = "follow_user_direction"
        explanation_text = (
            f"Understood — dropping the current question format for '{concept_label}'. "
            f"Tell me whether you want a plain summary from {cite_ref} or to switch sections."
        )
    elif approach == "hint_and_reframe":
        tutor_stance = "hint"
        next_step = "retry_or_request_example"
        hint_text = (
            f"Hint ({cite_ref}): focus on the mechanism tied to '{concept_label}' in the cited line "
            f"and state what condition it enforces."
        )
        reframe_text = (
            f"Simpler angle: what problem happens if '{concept_label}' is missing or ignored in {cite_ref}?"
        )
    elif approach == "explanation_and_worked_example":
        tutor_stance = "worked_example"
        next_step = "independent_application"
        reveals_scaffold = True
        hint_text = f"Key source anchor: {cite_ref}."
        explanation_text = (
            f"Plain explanation for '{concept_label}' ({cite_ref}): {cite_quote} "
            f"In short, this rule specifies the concrete safeguard required by the source text."
        ).strip()
        worked_example_text = (
            f"Worked example ({cite_ref}): Step 1 — identify '{concept_label}' in {cite_quote or cite_ref}. "
            f"Step 2 — trace what the system accepts vs rejects when that condition is met or violated. "
            f"Next, we will verify your understanding with a fresh independent application check."
        )
    elif approach == "direct_answer_and_walkthrough":
        tutor_stance = "direct_answer_and_walkthrough"
        next_step = "independent_application"
        reveals_scaffold = True
        hint_text = f"Key source anchor: {cite_ref}."
        explanation_text = (
            f"Step-by-step walkthrough for '{concept_label}' ({cite_ref}): "
            f"1) Source statement: {cite_quote or cite_ref}. "
            f"2) Operational effect: apply the stated rule directly to determine valid vs rejected behavior."
        )
        worked_example_text = (
            f"Worked example ({cite_ref}): Take a concrete operation referencing '{concept_label}', "
            f"check it against {cite_quote or cite_ref}, and verify why compliant requests proceed while stale/invalid ones fail."
        )
        direct_answer_text = (
            f"Direct source-grounded answer ({cite_ref}): {cite_quote or explanation_text}"
        )
    else:
        tutor_stance = "independent_application" if awaiting_indep else "assess"
        next_step = "independent_application" if awaiting_indep else "understanding_check"

    return {
        "policy_schema_version": guidance["schema_version"],
        "mode": guidance["mode"],
        "approach": approach,
        "tutor_stance": tutor_stance,
        "stuck_count": guidance["stuck_count"],
        "effective_stuck": escalation["effective_stuck"],
        "max_questions_per_turn": escalation["max_questions_per_turn"],
        "forbid_repeating_prior_question": escalation["forbid_repeating_prior_question"],
        "next_help_moves": list(escalation["next_help_moves"]),
        "next_step": next_step,
        "reveals_scaffold": reveals_scaffold,
        "hint": hint_text,
        "reframe": reframe_text,
        "explanation": explanation_text,
        "worked_example": worked_example_text,
        "direct_answer": direct_answer_text,
        "source_citations": cites,
        "instructions": guidance["instructions"],
        "constraints": dict(guidance["constraints"]),
        "extra_llm_calls": guidance["extra_llm_calls"],
        "permissions_granted": list(guidance["permissions_granted"]),
        "spawns_mimi_air": guidance["spawns_mimi_air"],
        "writes_long_term_memory": guidance["writes_long_term_memory"],
        "turn_context_summary": guidance["turn_context_summary"],
    }


class LearningEngine:
    """Durable Learning P0/V17M workflow engine backed by `DomainStateStore` and pluggable `TutorBackend`."""

    def __init__(
        self,
        state_root: str | Path,
        *,
        allowed_roots: Sequence[str | Path],
        tutor_backend: TutorBackend | None = None,
    ) -> None:
        self.store = DomainStateStore(state_root, LEARNING_PLUGIN_ID)
        self.allowed_roots = tuple(Path(os.path.realpath(str(p))) for p in allowed_roots)
        self.tutor: TutorBackend = tutor_backend or LocalFixtureTutorBackend()

    def _session_segments(self, session_id: str) -> tuple[str, str]:
        safe_id = validate_safe_key(session_id, "$.session_id")
        return ("sessions", f"{safe_id}.json")

    def _new_concept_record(
        self,
        *,
        concept_id: str,
        section_id: str,
        label: str,
        material_hash: str,
        outline_revision: int,
    ) -> dict[str, Any]:
        return {
            "concept_id": concept_id,
            "section_id": section_id,
            "label": label,
            "status": "unverified",
            "mastered": False,
            "mastered_at": None,
            "material_hash": material_hash,
            "outline_revision": int(outline_revision),
            "question_id": None,
            "actual_answer": None,
            "answer_sha256": None,
            "citation_evidence": [],
            "independent_check": False,
            "check_kind": None,
            "stuck_count": 0,
            "tutor_stance": "assess",
            "awaiting_independent_check": False,
            "scaffolded_question_ids": [],
            "attempt_count": 0,
            "last_attempt_id": None,
            "invalidation_reason": None,
            "invalidated_at": None,
            "evidence_history": [],
        }

    def _ensure_section_concepts(
        self,
        session: dict[str, Any],
        section: Mapping[str, Any],
        lesson: Mapping[str, Any] | None = None,
    ) -> list[str]:
        sec_id = str(section.get("section_id") or "sec-1")
        concept_map: dict[str, dict[str, Any]] = session.setdefault("concept_mastery", {})
        existing_ids = [
            cid
            for cid, rec in concept_map.items()
            if rec.get("section_id") == sec_id and not rec.get("archived")
        ]
        if len(existing_ids) >= 2:
            return existing_ids

        derived = _derive_section_concepts(section, lesson, max_concepts=2)
        mat_hash = str(session.get("material_hash") or "")
        out_rev = int(session.get("outline_revision", 1))
        for cid, label in derived:
            if cid not in concept_map:
                concept_map[cid] = self._new_concept_record(
                    concept_id=cid,
                    section_id=sec_id,
                    label=label,
                    material_hash=mat_hash,
                    outline_revision=out_rev,
                )
                existing_ids.append(cid)
            elif concept_map[cid].get("archived"):
                concept_map[cid]["archived"] = False
                if cid not in existing_ids:
                    existing_ids.append(cid)
            if len(existing_ids) >= 2:
                break
        return existing_ids

    def _ensure_session_schema(self, session: dict[str, Any]) -> dict[str, Any]:
        """Upgrade legacy V17P sessions in-place without losing any persisted fields or history."""
        session.setdefault("schema_version", LEARNING_SESSION_SCHEMA_VERSION)
        if not session.get("material_hash"):
            session["material_hash"] = compute_material_fingerprint(session.get("source_files") or [])
        session.setdefault("concept_mastery", {})
        session.setdefault("section_reading", {})
        session.setdefault("read_history", [])
        session.setdefault("recheck_history", [])
        session.setdefault("material_history", [])
        session.setdefault("prior_questions", [])
        session.setdefault("all_sections_read", False)
        session.setdefault("section_mastery", {})
        session.setdefault("mastery_summary", {})
        for sec in session.get("outline", {}).get("sections") or []:
            sec_id = str(sec.get("section_id") or "")
            if sec_id:
                self._ensure_section_concepts(session, sec, session.get("lessons", {}).get(sec_id))
                session["section_reading"].setdefault(
                    sec_id,
                    {
                        "section_id": sec_id,
                        "read": bool(session.get("read_completed")) and sec_id in (session.get("lessons") or {}),
                        "read_confirmed": bool(session.get("read_completed")) and sec_id in (session.get("lessons") or {}),
                        "status": "read" if (bool(session.get("read_completed")) and sec_id in (session.get("lessons") or {})) else "unread",
                        "material_hash": session["material_hash"],
                        "outline_revision": int(session.get("outline_revision", 1)),
                        "confirmed_at": None,
                        "evidence": None,
                        "invalidation_reason": None,
                    },
                )
        return session

    def _invalidate_concept(
        self,
        session: dict[str, Any],
        concept: dict[str, Any],
        *,
        reason: str,
        now: str,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        event: dict[str, Any] = {
            "event": "invalidated",
            "concept_id": concept["concept_id"],
            "section_id": concept["section_id"],
            "previous_status": concept.get("status"),
            "previous_mastered": bool(concept.get("mastered", False)),
            "previous_material_hash": concept.get("material_hash"),
            "previous_outline_revision": concept.get("outline_revision"),
            "previous_question_id": concept.get("question_id"),
            "reason": reason,
            "invalidated_at": now,
        }
        if details:
            event.update(dict(details))
        concept.setdefault("evidence_history", []).append(event)
        session.setdefault("recheck_history", []).append(event)
        concept["status"] = "needs_recheck"
        concept["mastered"] = False
        concept["mastered_at"] = None
        concept["independent_check"] = False
        concept["invalidation_reason"] = reason
        concept["invalidated_at"] = now

    def _reconcile_source_material_changes(
        self,
        session: dict[str, Any],
        docs: Sequence[SourceDocument] | None = None,
    ) -> bool:
        """Detect on-disk source material changes and invalidate affected mastery/reading while preserving history."""
        source_files = list(session.get("source_files") or [])
        if not source_files:
            return False

        docs_by_id = {d.source_id: d for d in docs} if docs is not None else {}
        changed_source_ids: list[str] = []
        updated_sources: list[dict[str, Any]] = []

        for sf in source_files:
            sid = str(sf.get("source_id") or "")
            old_sha = str(sf.get("sha256") or "")
            new_sha = old_sha
            new_line_count = int(sf.get("line_count", 0))

            if sid in docs_by_id:
                d = docs_by_id[sid]
                new_sha = d.sha256
                new_line_count = len(d.lines)
            else:
                raw_path = sf.get("path")
                if isinstance(raw_path, str) and raw_path:
                    p = Path(os.path.realpath(raw_path))
                    if self._is_path_allowed(p) and p.is_file():
                        raw_bytes = p.read_bytes()
                        new_sha = hashlib.sha256(raw_bytes).hexdigest()
                        new_line_count = len(raw_bytes.decode("utf-8").splitlines())

            entry = dict(sf)
            if new_sha != old_sha:
                changed_source_ids.append(sid)
                entry["sha256"] = new_sha
                entry["line_count"] = new_line_count
            updated_sources.append(entry)

        if not changed_source_ids:
            return False

        now = utc_now_iso()
        old_mat_hash = str(session.get("material_hash") or compute_material_fingerprint(source_files))
        new_mat_hash = compute_material_fingerprint(updated_sources)
        session["source_files"] = updated_sources
        session["material_hash"] = new_mat_hash
        session.setdefault("material_history", []).append(
            {
                "old_material_hash": old_mat_hash,
                "new_material_hash": new_mat_hash,
                "changed_source_ids": list(changed_source_ids),
                "detected_at": now,
            }
        )

        affected_sec_ids = {
            str(sec.get("section_id"))
            for sec in (session.get("outline", {}).get("sections") or [])
            if str(sec.get("source_id") or "") in changed_source_ids or len(updated_sources) == 1
        }
        for cid, concept in session.get("concept_mastery", {}).items():
            if concept.get("archived"):
                continue
            if concept.get("section_id") in affected_sec_ids:
                if concept.get("status") in ("mastered", "needs_independent_check", "in_progress"):
                    self._invalidate_concept(
                        session,
                        concept,
                        reason="material_changed",
                        now=now,
                        details={"new_material_hash": new_mat_hash, "changed_source_ids": list(changed_source_ids)},
                    )
                else:
                    concept["material_hash"] = new_mat_hash

        for sec_id in affected_sec_ids:
            sr = session.get("section_reading", {}).get(sec_id)
            if isinstance(sr, dict) and sr.get("read"):
                sr["read"] = False
                sr["read_confirmed"] = False
                sr["status"] = "needs_recheck"
                sr["invalidation_reason"] = "material_changed"
            lesson = session.get("lessons", {}).get(sec_id)
            if isinstance(lesson, dict):
                lesson["read"] = False
                lesson["read_confirmed"] = False
                lesson["stale_material"] = True

        active_q = session.get("active_question")
        if isinstance(active_q, dict) and active_q.get("section_id") in affected_sec_ids:
            active_q["stale"] = True
            active_q["stale_reason"] = "material_changed"

        self._recompute_mastery_state(session)
        return True

    def _recompute_mastery_state(self, session: dict[str, Any]) -> dict[str, Any]:
        """Recompute honest section-level and session-level mastery from bound concept records."""
        sections = list(session.get("outline", {}).get("sections") or [])
        concept_map: dict[str, dict[str, Any]] = session.setdefault("concept_mastery", {})
        reading_map: dict[str, dict[str, Any]] = session.setdefault("section_reading", {})
        lessons_map: dict[str, dict[str, Any]] = session.setdefault("lessons", {})

        section_mastery: dict[str, dict[str, Any]] = {}
        total_concepts = 0
        mastered_concepts_total = 0
        needs_recheck_total = 0
        unverified_total = 0
        read_sections_count = 0
        mastered_sections_count = 0

        for sec in sections:
            sec_id = str(sec.get("section_id") or "")
            if not sec_id:
                continue
            cids = self._ensure_section_concepts(session, sec, lessons_map.get(sec_id))
            sr = reading_map.get(sec_id) or {}
            is_read = bool(sr.get("read", False))
            is_read_confirmed = bool(sr.get("read_confirmed", False))
            if is_read:
                read_sections_count += 1

            m_cids: list[str] = []
            recheck_cids: list[str] = []
            unver_cids: list[str] = []
            for cid in cids:
                rec = concept_map[cid]
                st = str(rec.get("status") or "unverified")
                if rec.get("mastered") and st == "mastered":
                    m_cids.append(cid)
                elif st == "needs_recheck":
                    recheck_cids.append(cid)
                else:
                    unver_cids.append(cid)

            total_concepts += len(cids)
            mastered_concepts_total += len(m_cids)
            needs_recheck_total += len(recheck_cids)
            unverified_total += len(unver_cids)

            sec_mastered = len(cids) > 0 and len(m_cids) == len(cids)
            if sec_mastered:
                mastered_sections_count += 1
                sec_status = "mastered"
            elif recheck_cids:
                sec_status = "needs_recheck"
            elif m_cids:
                sec_status = "partial_mastery"
            elif is_read:
                sec_status = "read"
            elif sec_id in lessons_map:
                sec_status = "lesson_built"
            else:
                sec_status = "unverified"

            section_mastery[sec_id] = {
                "section_id": sec_id,
                "title": sec.get("title"),
                "read": is_read,
                "read_confirmed": is_read_confirmed,
                "concept_ids": list(cids),
                "mastered_concepts": m_cids,
                "needs_recheck_concepts": recheck_cids,
                "unverified_concepts": unver_cids,
                "mastered_count": len(m_cids),
                "total_concepts": len(cids),
                "status": sec_status,
                "mastered": sec_mastered,
            }

        total_sections = len(section_mastery)
        all_sections_read = total_sections > 0 and read_sections_count == total_sections
        all_concepts_mastered = (
            total_sections > 0
            and mastered_sections_count == total_sections
            and total_concepts > 0
            and mastered_concepts_total == total_concepts
            and needs_recheck_total == 0
        )

        mastery_summary = {
            "total_sections": total_sections,
            "read_sections": read_sections_count,
            "mastered_sections": mastered_sections_count,
            "total_concepts": total_concepts,
            "mastered_concepts": mastered_concepts_total,
            "needs_recheck_concepts": needs_recheck_total,
            "unverified_concepts": unverified_total,
            "all_sections_read": all_sections_read,
            "all_concepts_mastered": all_concepts_mastered,
        }

        session["section_mastery"] = section_mastery
        session["mastery_summary"] = mastery_summary
        session["all_sections_read"] = all_sections_read
        session["read_completed"] = read_sections_count > 0
        session["mastered"] = all_concepts_mastered

        if all_concepts_mastered:
            session["status"] = "mastered"
            if not session.get("mastered_at"):
                session["mastered_at"] = utc_now_iso()
        else:
            session["mastered_at"] = None
            if needs_recheck_total > 0:
                session["status"] = "needs_recheck"
            elif mastered_concepts_total > 0:
                session["status"] = "partial_mastery"
            elif session["read_completed"]:
                session["status"] = "read"
            elif lessons_map:
                session["status"] = "lesson_built"
            else:
                session["status"] = "outlined"

        return mastery_summary

    def _is_path_allowed(self, real_p: Path) -> bool:
        for root in self.allowed_roots:
            try:
                real_p.relative_to(root)
                return True
            except ValueError:
                continue
        return False

    def _load_session(self, session_id: str) -> dict[str, Any]:
        sess = self.store.read_json(*self._session_segments(session_id))
        if sess is None:
            raise PluginContractError("E_NOT_INSTALLED", f"Learning session {session_id!r} not found")
        return self._ensure_session_schema(sess)

    def _save_session(self, session: dict[str, Any]) -> tuple[Path, str]:
        session["updated_at"] = utc_now_iso()
        return self.store.write_json(session, *self._session_segments(session["session_id"]))

    def _load_authorized_documents(self, source_paths: Sequence[str]) -> list[SourceDocument]:
        if not source_paths:
            raise PluginContractError("E_BAD_MANIFEST", "At least one authorized source_path is required")
        docs: list[SourceDocument] = []
        for idx, raw_path in enumerate(source_paths, start=1):
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise PluginContractError("E_BAD_MANIFEST", f"Invalid source_path at index {idx - 1}")
            p = Path(raw_path)
            if not p.is_absolute():
                raise PluginContractError("E_BAD_MANIFEST", "source_path must be an absolute path")
            real_p = Path(os.path.realpath(str(p)))
            if not self._is_path_allowed(real_p):
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    f"Source text file {real_p.name!r} is outside authorized roots",
                )
            if not real_p.is_file():
                raise PluginContractError("E_NOT_INSTALLED", f"Source text file does not exist: {real_p.name}")
            raw_bytes = real_p.read_bytes()
            if len(raw_bytes) > MAX_SOURCE_TEXT_BYTES:
                raise PluginContractError("E_BAD_MANIFEST", "Source text file exceeds 1 MiB bound")
            text_val = raw_bytes.decode("utf-8")
            lines = tuple(text_val.splitlines())
            if not lines:
                raise PluginContractError("E_BAD_MANIFEST", f"Source text file {real_p.name!r} is empty")
            docs.append(
                SourceDocument(
                    source_id=f"src-{idx}",
                    path=str(real_p),
                    name=real_p.name,
                    sha256=hashlib.sha256(raw_bytes).hexdigest(),
                    lines=lines,
                )
            )
        return docs

    def create_outline(
        self,
        *,
        session_id: str,
        source_paths: Sequence[str],
        title: str | None = None,
        turn_context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        safe_id = validate_safe_key(session_id, "$.session_id")
        docs = self._load_authorized_documents(source_paths)
        outline_result = self.tutor.create_outline(docs, title=title)

        now = utc_now_iso()
        source_files = [
            {
                "source_id": d.source_id,
                "path": d.path,
                "name": d.name,
                "sha256": d.sha256,
                "line_count": len(d.lines),
            }
            for d in docs
        ]
        material_hash = compute_material_fingerprint(source_files)
        session: dict[str, Any] = {
            "schema_version": LEARNING_SESSION_SCHEMA_VERSION,
            "plugin_id": LEARNING_PLUGIN_ID,
            "version": LEARNING_VERSION,
            "session_id": safe_id,
            "status": "outlined",
            "read_completed": False,
            "all_sections_read": False,
            "mastered": False,
            "mastered_at": None,
            "created_at": now,
            "updated_at": now,
            "tutor_metadata": outline_result["tutor_metadata"],
            "source_files": source_files,
            "material_hash": material_hash,
            "material_history": [],
            "outline_revision": 1,
            "outline": {
                "title": outline_result["title"],
                "sections": outline_result["sections"],
            },
            "lessons": {},
            "section_reading": {},
            "read_history": [],
            "concept_mastery": {},
            "section_mastery": {},
            "mastery_summary": {},
            "recheck_history": [],
            "prior_questions": [],
            "active_section_id": outline_result["sections"][0]["section_id"],
            "active_question": None,
            "assessment_history": [],
        }
        self._ensure_session_schema(session)
        self._recompute_mastery_state(session)
        tutor_guidance = build_study_tutor_guidance(
            mode="study",
            stuck_count=0,
            turn_context=turn_context,
        )
        state_path, _ = self._save_session(session)
        return {
            "session_id": safe_id,
            "status": session["status"],
            "read_completed": session["read_completed"],
            "all_sections_read": session["all_sections_read"],
            "mastered": session["mastered"],
            "material_hash": session["material_hash"],
            "outline_revision": session["outline_revision"],
            "outline": session["outline"],
            "concept_mastery": copy.deepcopy(session["concept_mastery"]),
            "section_mastery": copy.deepcopy(session["section_mastery"]),
            "mastery_summary": copy.deepcopy(session["mastery_summary"]),
            "tutor_guidance": tutor_guidance,
            "tutor_metadata": session["tutor_metadata"],
            "state_path": str(state_path),
        }

    def edit_outline(
        self,
        *,
        session_id: str,
        sections: list[dict[str, Any]] | None = None,
        rename: Mapping[str, str] | None = None,
        reorder: Sequence[str] | None = None,
        add_section: Mapping[str, Any] | None = None,
        remove_section_id: str | None = None,
    ) -> dict[str, Any]:
        session = self._load_session(session_id)
        self._reconcile_source_material_changes(session)
        old_sections = {str(s["section_id"]): copy.deepcopy(s) for s in session["outline"]["sections"]}
        current_sections: list[dict[str, Any]] = [copy.deepcopy(s) for s in session["outline"]["sections"]]

        if sections is not None:
            if not isinstance(sections, list) or not sections:
                raise PluginContractError("E_BAD_MANIFEST", "Edited sections must be a non-empty list")
            current_sections = [dict(sec) for sec in sections]

        if rename is not None:
            for sec in current_sections:
                sid = str(sec.get("section_id"))
                if sid in rename:
                    new_title = str(rename[sid]).strip()
                    if not new_title:
                        raise PluginContractError("E_BAD_MANIFEST", "Renamed section title must be non-empty")
                    sec["title"] = new_title

        if add_section is not None:
            new_sec = dict(add_section)
            if not new_sec.get("section_id") or not new_sec.get("title"):
                raise PluginContractError("E_BAD_MANIFEST", "add_section requires section_id and title")
            current_sections.append(new_sec)

        if remove_section_id is not None:
            filtered = [s for s in current_sections if s.get("section_id") != remove_section_id]
            if not filtered:
                raise PluginContractError("E_BAD_MANIFEST", "Cannot remove the last remaining outline section")
            current_sections = filtered

        if reorder is not None:
            by_id = {str(s["section_id"]): s for s in current_sections}
            if set(reorder) != set(by_id.keys()) or len(reorder) != len(by_id):
                raise PluginContractError("E_BAD_MANIFEST", "reorder must include every existing section_id exactly once")
            current_sections = [by_id[sid] for sid in reorder]

        new_sections = {str(s["section_id"]): s for s in current_sections}
        affected_section_ids: list[str] = []
        removed_section_ids = [sid for sid in old_sections if sid not in new_sections]
        added_section_ids = [sid for sid in new_sections if sid not in old_sections]
        content_fields = ("title", "source_id", "line_start", "line_end", "summary", "key_terms")
        for sid, new_sec in new_sections.items():
            old_sec = old_sections.get(sid)
            if old_sec is not None:
                if any(old_sec.get(f) != new_sec.get(f) for f in content_fields):
                    affected_section_ids.append(sid)

        now = utc_now_iso()
        new_rev = int(session["outline_revision"]) + 1
        session["outline"]["sections"] = current_sections
        session["outline_revision"] = new_rev
        session["active_section_id"] = current_sections[0]["section_id"]

        for sid in affected_section_ids:
            for concept in session["concept_mastery"].values():
                if concept.get("archived") or concept.get("section_id") != sid:
                    continue
                if concept.get("status") in ("mastered", "needs_independent_check", "in_progress"):
                    self._invalidate_concept(
                        session,
                        concept,
                        reason="outline_changed",
                        now=now,
                        details={"new_outline_revision": new_rev},
                    )
                else:
                    concept["outline_revision"] = new_rev
            sr = session["section_reading"].get(sid)
            if isinstance(sr, dict) and sr.get("read"):
                sr["read"] = False
                sr["read_confirmed"] = False
                sr["status"] = "needs_recheck"
                sr["invalidation_reason"] = "outline_changed"
            lesson = session["lessons"].get(sid)
            if isinstance(lesson, dict):
                lesson["read"] = False
                lesson["read_confirmed"] = False
                lesson["stale_outline"] = True

        for sid in removed_section_ids:
            for concept in session["concept_mastery"].values():
                if concept.get("section_id") == sid and not concept.get("archived"):
                    if concept.get("status") in ("mastered", "needs_independent_check", "in_progress"):
                        self._invalidate_concept(
                            session,
                            concept,
                            reason="outline_section_removed",
                            now=now,
                            details={"new_outline_revision": new_rev},
                        )
                    concept["archived"] = True

        for sid in added_section_ids:
            sec = new_sections[sid]
            self._ensure_section_concepts(session, sec, None)
            session["section_reading"].setdefault(
                sid,
                {
                    "section_id": sid,
                    "read": False,
                    "read_confirmed": False,
                    "status": "unread",
                    "material_hash": session["material_hash"],
                    "outline_revision": new_rev,
                    "confirmed_at": None,
                    "evidence": None,
                    "invalidation_reason": None,
                },
            )

        active_q = session.get("active_question")
        if isinstance(active_q, dict) and active_q.get("section_id") in (set(affected_section_ids) | set(removed_section_ids)):
            active_q["stale"] = True
            active_q["stale_reason"] = "outline_changed"

        self._recompute_mastery_state(session)
        state_path, _ = self._save_session(session)

        return {
            "session_id": session["session_id"],
            "status": session["status"],
            "read_completed": session["read_completed"],
            "mastered": session["mastered"],
            "outline_revision": session["outline_revision"],
            "outline": session["outline"],
            "affected_section_ids": affected_section_ids,
            "added_section_ids": added_section_ids,
            "removed_section_ids": removed_section_ids,
            "concept_mastery": copy.deepcopy(session["concept_mastery"]),
            "section_mastery": copy.deepcopy(session["section_mastery"]),
            "mastery_summary": copy.deepcopy(session["mastery_summary"]),
            "state_path": str(state_path),
        }

    def confirm_read(
        self,
        *,
        session_id: str,
        section_id: str | None = None,
        read_evidence: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Explicitly record user read confirmation or verified reading evidence for a section."""
        session = self._load_session(session_id)
        docs = self._load_authorized_documents([sf["path"] for sf in session["source_files"]])
        self._reconcile_source_material_changes(session, docs)

        target_sec_id = section_id or session.get("active_section_id")
        section = next(
            (s for s in session["outline"]["sections"] if s.get("section_id") == target_sec_id),
            None,
        )
        if section is None:
            raise PluginContractError("E_BAD_MANIFEST", f"Unknown outline section_id {target_sec_id!r}")
        if read_evidence is not None and not _is_verified_read_evidence(read_evidence):
            raise PluginContractError("E_BAD_MANIFEST", "Provided read_evidence is not verified/confirmed")

        now = utc_now_iso()
        evidence_kind = "verified_reading_evidence" if read_evidence else "explicit_user_confirmation"
        record = {
            "section_id": target_sec_id,
            "material_hash": session["material_hash"],
            "outline_revision": session["outline_revision"],
            "confirmed_at": now,
            "evidence_kind": evidence_kind,
            "evidence": dict(read_evidence) if isinstance(read_evidence, Mapping) else {"confirmed": True},
        }
        session["read_history"].append(record)
        session["section_reading"][target_sec_id] = {
            "section_id": target_sec_id,
            "read": True,
            "read_confirmed": True,
            "status": "read",
            "material_hash": session["material_hash"],
            "outline_revision": session["outline_revision"],
            "confirmed_at": now,
            "evidence": record["evidence"],
            "invalidation_reason": None,
        }
        if isinstance(session["lessons"].get(target_sec_id), dict):
            session["lessons"][target_sec_id]["read"] = True
            session["lessons"][target_sec_id]["read_confirmed"] = True
            session["lessons"][target_sec_id]["read_confirmed_at"] = now

        self._recompute_mastery_state(session)
        state_path, _ = self._save_session(session)
        return {
            "session_id": session["session_id"],
            "section_id": target_sec_id,
            "read": True,
            "read_confirmed": True,
            "status": session["status"],
            "read_completed": session["read_completed"],
            "all_sections_read": session["all_sections_read"],
            "mastered": session["mastered"],
            "material_hash": session["material_hash"],
            "outline_revision": session["outline_revision"],
            "read_record": record,
            "section_mastery": copy.deepcopy(session["section_mastery"]),
            "mastery_summary": copy.deepcopy(session["mastery_summary"]),
            "state_path": str(state_path),
        }

    def build_lesson(
        self,
        *,
        session_id: str,
        section_id: str | None = None,
        mark_read: bool = False,
        read_confirmed: bool = False,
        read_evidence: Mapping[str, Any] | None = None,
        turn_context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        session = self._load_session(session_id)
        docs = self._load_authorized_documents([sf["path"] for sf in session["source_files"]])
        self._reconcile_source_material_changes(session, docs)

        target_sec_id = section_id or session.get("active_section_id")
        section = next(
            (s for s in session["outline"]["sections"] if s.get("section_id") == target_sec_id),
            None,
        )
        if section is None:
            raise PluginContractError("E_BAD_MANIFEST", f"Unknown outline section_id {target_sec_id!r}")

        lesson = self.tutor.build_lesson(docs, section)
        # Re-verify every single citation directly against disk before persisting!
        doc_map = {d.source_id: d for d in docs}
        verified_cites = []
        for cite in lesson.get("citations") or []:
            doc = doc_map.get(str(cite.get("source_id"))) or docs[0]
            verified_cites.append(
                doc.verify_citation(int(cite["line_start"]), int(cite["line_end"]), str(cite["quote"]))
            )
        if not verified_cites:
            raise PluginContractError("E_BAD_MANIFEST", "Lesson must include at least one verified source citation")
        now = utc_now_iso()
        lesson["citations"] = verified_cites
        lesson["built_at"] = now
        lesson["material_hash"] = session["material_hash"]
        lesson["outline_revision"] = session["outline_revision"]

        explicit_read = bool(mark_read) or bool(read_confirmed) or _is_verified_read_evidence(read_evidence)
        sec_id = section["section_id"]
        prev_sr = session["section_reading"].get(sec_id) or {}
        already_confirmed_current = (
            bool(prev_sr.get("read"))
            and prev_sr.get("material_hash") == session["material_hash"]
            and int(prev_sr.get("outline_revision") or 0) == int(session["outline_revision"])
        )

        # STRICT V17M-W09 INVARIANT: generating/returning a lesson NEVER automatically marks it read!
        if explicit_read:
            evidence_kind = "verified_reading_evidence" if _is_verified_read_evidence(read_evidence) else "explicit_user_confirmation"
            read_rec = {
                "section_id": sec_id,
                "material_hash": session["material_hash"],
                "outline_revision": session["outline_revision"],
                "confirmed_at": now,
                "evidence_kind": evidence_kind,
                "evidence": dict(read_evidence) if isinstance(read_evidence, Mapping) else {"confirmed": True},
            }
            session["read_history"].append(read_rec)
            session["section_reading"][sec_id] = {
                "section_id": sec_id,
                "read": True,
                "read_confirmed": True,
                "status": "read",
                "material_hash": session["material_hash"],
                "outline_revision": session["outline_revision"],
                "confirmed_at": now,
                "evidence": read_rec["evidence"],
                "invalidation_reason": None,
            }
            lesson["read"] = True
            lesson["read_confirmed"] = True
            lesson["read_confirmed_at"] = now
        elif already_confirmed_current:
            lesson["read"] = True
            lesson["read_confirmed"] = True
            lesson["read_confirmed_at"] = prev_sr.get("confirmed_at")
        else:
            session["section_reading"][sec_id] = {
                "section_id": sec_id,
                "read": False,
                "read_confirmed": False,
                "status": "unread",
                "material_hash": session["material_hash"],
                "outline_revision": session["outline_revision"],
                "confirmed_at": None,
                "evidence": None,
                "invalidation_reason": None,
            }
            lesson["read"] = False
            lesson["read_confirmed"] = False
            lesson["read_confirmed_at"] = None

        concept_ids = self._ensure_section_concepts(session, section, lesson)
        lesson["concept_ids"] = list(concept_ids)
        session["lessons"][sec_id] = lesson
        session["active_section_id"] = sec_id
        session["tutor_metadata"] = lesson["tutor_metadata"]

        self._recompute_mastery_state(session)
        tutor_guidance = build_study_tutor_guidance(
            mode="study",
            stuck_count=0,
            turn_context=turn_context,
            lesson=lesson,
        )
        state_path, _ = self._save_session(session)
        return {
            "session_id": session["session_id"],
            "status": session["status"],
            "read": lesson["read"],
            "read_confirmed": lesson["read_confirmed"],
            "read_completed": session["read_completed"],
            "all_sections_read": session["all_sections_read"],
            "mastered": session["mastered"],
            "material_hash": session["material_hash"],
            "outline_revision": session["outline_revision"],
            "concept_ids": list(concept_ids),
            "lesson": lesson,
            "section_mastery": copy.deepcopy(session["section_mastery"]),
            "mastery_summary": copy.deepcopy(session["mastery_summary"]),
            "tutor_guidance": tutor_guidance,
            "tutor_metadata": lesson["tutor_metadata"],
            "state_path": str(state_path),
        }

    def ask_question(
        self,
        *,
        session_id: str,
        section_id: str | None = None,
        concept_id: str | None = None,
        check_kind: str | None = None,
        user_message: str | None = None,
        mode: str | None = "study",
        turn_context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        session = self._load_session(session_id)
        docs = self._load_authorized_documents([sf["path"] for sf in session["source_files"]])
        self._reconcile_source_material_changes(session, docs)

        target_sec_id = section_id or session.get("active_section_id")
        lesson = session["lessons"].get(target_sec_id)
        if not isinstance(lesson, dict):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                f"Lesson for section {target_sec_id!r} must be built before asking an assessment question",
            )
        section = next(
            (s for s in session["outline"]["sections"] if s.get("section_id") == target_sec_id),
            {"section_id": target_sec_id, "title": lesson.get("title", target_sec_id)},
        )
        sec_concept_ids = self._ensure_section_concepts(session, section, lesson)

        if concept_id:
            target_cid = str(concept_id)
            if target_cid not in session["concept_mastery"]:
                label = target_cid.split(":", 1)[1] if ":" in target_cid else target_cid
                session["concept_mastery"][target_cid] = self._new_concept_record(
                    concept_id=target_cid,
                    section_id=target_sec_id,
                    label=label,
                    material_hash=session["material_hash"],
                    outline_revision=session["outline_revision"],
                )
        else:
            recheck_first = [
                cid for cid in sec_concept_ids
                if session["concept_mastery"][cid].get("status") == "needs_recheck"
            ]
            unmastered = [
                cid for cid in sec_concept_ids
                if not session["concept_mastery"][cid].get("mastered")
            ]
            target_cid = (recheck_first or unmastered or sec_concept_ids)[0]

        concept = session["concept_mastery"][target_cid]
        prior_prompts = list(session.get("prior_questions") or [])

        # Check W10 study mode policy BEFORE asking another quiz question (no infinite quizzing loops!).
        confusion_in_msg = _is_confusion_or_help_request(user_message)
        pushback_in_msg = _is_conversational_pushback(user_message)
        if confusion_in_msg:
            concept["stuck_count"] = int(concept.get("stuck_count", 0)) + 1

        tutor_guidance = build_study_tutor_guidance(
            mode=mode,
            stuck_count=int(concept.get("stuck_count", 0)),
            user_text=user_message,
            turn_context=turn_context,
            prior_questions=prior_prompts,
            lesson=lesson,
            concept=concept,
            question=session.get("active_question"),
        )

        # If learner explicitly expressed confusion/pushback during ask_question and didn't explicitly
        # request an independent_application check, pivot cleanly to hint/explanation/worked_example!
        if (confusion_in_msg or pushback_in_msg) and check_kind != "independent_application":
            concept["tutor_stance"] = tutor_guidance["tutor_stance"]
            if tutor_guidance["reveals_scaffold"]:
                concept["awaiting_independent_check"] = True
                active_q = session.get("active_question")
                if (
                    isinstance(active_q, dict)
                    and active_q.get("concept_id") == target_cid
                    and active_q.get("question_id") not in concept["scaffolded_question_ids"]
                ):
                    concept["scaffolded_question_ids"].append(active_q["question_id"])
            self._recompute_mastery_state(session)
            state_path, _ = self._save_session(session)
            return {
                "session_id": session["session_id"],
                "status": session["status"],
                "read_completed": session["read_completed"],
                "mastered": session["mastered"],
                "concept_id": target_cid,
                "question": None,
                "question_suppressed": True,
                "tutor_stance": tutor_guidance["tutor_stance"],
                "tutor_guidance": tutor_guidance,
                "concept_mastery": copy.deepcopy(concept),
                "mastery_summary": copy.deepcopy(session["mastery_summary"]),
                "tutor_metadata": session["tutor_metadata"],
                "state_path": str(state_path),
            }

        effective_check_kind = check_kind or (
            "independent_application"
            if concept.get("awaiting_independent_check")
            else "understanding_check"
        )
        prior_concept_attempts = len(
            [
                e for e in session.get("assessment_history") or []
                if e.get("concept_id") == target_cid
            ]
        ) + len(concept.get("scaffolded_question_ids") or [])

        question = self.tutor.ask_question(
            docs,
            lesson,
            concept_id=target_cid,
            concept_label=concept["label"],
            check_kind=effective_check_kind,
            attempt_variant=prior_concept_attempts,
            policy_instructions=tutor_guidance["instructions"],
        )
        # Ensure fresh independent_application question never collides with a previously scaffolded question_id
        scaffolded_ids = set(concept.get("scaffolded_question_ids") or [])
        if effective_check_kind == "independent_application" and question["question_id"] in scaffolded_ids:
            question["question_id"] = f"{question['question_id']}-indep-{len(scaffolded_ids) + 1}"

        now = utc_now_iso()
        question["asked_at"] = now
        question["section_id"] = target_sec_id
        question["concept_id"] = target_cid
        question["concept_label"] = concept["label"]
        question["check_kind"] = effective_check_kind
        question["independent_check"] = effective_check_kind != "guided_check"
        question["material_hash"] = session["material_hash"]
        question["outline_revision"] = session["outline_revision"]
        question["stale"] = False

        session["active_section_id"] = target_sec_id
        session["active_question"] = question
        session["tutor_metadata"] = question["tutor_metadata"]
        if question.get("prompt"):
            session["prior_questions"] = (prior_prompts + [str(question["prompt"])])[-20:]
        concept["tutor_stance"] = (
            "independent_application"
            if effective_check_kind == "independent_application"
            else "assess"
        )
        self._recompute_mastery_state(session)
        state_path, _ = self._save_session(session)

        return {
            "session_id": session["session_id"],
            "status": session["status"],
            "read_completed": session["read_completed"],
            "mastered": session["mastered"],
            "concept_id": target_cid,
            "check_kind": effective_check_kind,
            "independent_check": question["independent_check"],
            "material_hash": session["material_hash"],
            "outline_revision": session["outline_revision"],
            "question_suppressed": False,
            "tutor_stance": concept["tutor_stance"],
            "tutor_guidance": tutor_guidance,
            "question": {
                "question_id": question["question_id"],
                "section_id": question["section_id"],
                "concept_id": target_cid,
                "concept_label": concept["label"],
                "check_kind": effective_check_kind,
                "independent_check": question["independent_check"],
                "material_hash": question["material_hash"],
                "outline_revision": question["outline_revision"],
                "prompt": question["prompt"],
                "source_citations": question["source_citations"],
                "rubric_criteria_count": len(question["rubric"]),
                "pass_threshold": question["pass_threshold"],
            },
            "tutor_metadata": question["tutor_metadata"],
            "state_path": str(state_path),
        }

    def submit_answer(
        self,
        *,
        session_id: str,
        question_id: str,
        answer: str,
        independent_check: bool | None = None,
        mode: str | None = "study",
        turn_context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        session = self._load_session(session_id)
        if not isinstance(answer, str) or not answer.strip():
            raise PluginContractError("E_BAD_MANIFEST", "Submitted answer must be a non-empty string")
        active_q = session.get("active_question")
        if not isinstance(active_q, dict) or active_q.get("question_id") != question_id:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                f"Question {question_id!r} does not match the active assessment question",
            )

        docs = self._load_authorized_documents([sf["path"] for sf in session["source_files"]])
        self._reconcile_source_material_changes(session, docs)

        sec_id = str(active_q["section_id"])
        lesson = session["lessons"].get(sec_id)
        section = next(
            (s for s in session["outline"]["sections"] if s.get("section_id") == sec_id),
            {"section_id": sec_id, "title": (lesson or {}).get("title", sec_id)},
        )
        sec_cids = self._ensure_section_concepts(session, section, lesson)
        target_cid = str(active_q.get("concept_id") or sec_cids[0])
        if target_cid not in session["concept_mastery"]:
            session["concept_mastery"][target_cid] = self._new_concept_record(
                concept_id=target_cid,
                section_id=sec_id,
                label=str(active_q.get("concept_label") or target_cid),
                material_hash=session["material_hash"],
                outline_revision=session["outline_revision"],
            )
        concept = session["concept_mastery"][target_cid]

        is_stale = (
            bool(active_q.get("stale"))
            or (
                bool(active_q.get("material_hash"))
                and active_q.get("material_hash") != session["material_hash"]
            )
            or (
                active_q.get("outline_revision") is not None
                and int(active_q.get("outline_revision")) != int(session["outline_revision"])
            )
        )

        confusion_or_help = _is_confusion_or_help_request(answer)
        pushback = _is_conversational_pushback(answer)
        evaluation = self.tutor.evaluate_answer(docs, active_q, answer)
        if confusion_or_help or pushback:
            evaluation["passed"] = False
            evaluation["score"] = 0.0
            evaluation["stuck_signal"] = True
            if not evaluation.get("feedback"):
                evaluation["feedback"] = "Learner requested help/pivot; shifting tutor stance."

        check_kind = str(active_q.get("check_kind") or "understanding_check")
        scaffolded_ids = set(concept.get("scaffolded_question_ids") or [])
        is_independent_check = bool(active_q.get("independent_check", True))
        if question_id in scaffolded_ids:
            is_independent_check = False
        if concept.get("awaiting_independent_check") and check_kind != "independent_application":
            is_independent_check = False
        if independent_check is False:
            is_independent_check = False

        evaluated_at = utc_now_iso()
        attempt_num = len(session["assessment_history"]) + 1
        attempt_id = f"att-{attempt_num}"
        prior_prompts = list(session.get("prior_questions") or [])

        if evaluation["passed"] and not is_stale:
            if is_independent_check:
                concept["status"] = "mastered"
                concept["mastered"] = True
                concept["mastered_at"] = evaluated_at
                concept["material_hash"] = session["material_hash"]
                concept["outline_revision"] = int(session["outline_revision"])
                concept["question_id"] = question_id
                concept["actual_answer"] = answer
                concept["answer_sha256"] = hashlib.sha256(answer.encode("utf-8")).hexdigest()
                concept["citation_evidence"] = list(evaluation["source_citations"])
                concept["independent_check"] = True
                concept["check_kind"] = check_kind
                concept["stuck_count"] = 0
                concept["awaiting_independent_check"] = False
                concept["invalidation_reason"] = None
                concept["invalidated_at"] = None
                concept["tutor_stance"] = "mastered"
                tutor_guidance = build_study_tutor_guidance(
                    mode=mode,
                    stuck_count=0,
                    user_text=None,
                    turn_context=turn_context,
                    prior_questions=prior_prompts,
                    lesson=lesson,
                    concept=concept,
                    question=active_q,
                )
                tutor_guidance["tutor_stance"] = "mastered"
                tutor_guidance["next_step"] = "next_concept"
            else:
                # Passed on an assisted/scaffolded question — requires a fresh independent_application check!
                concept["status"] = "needs_independent_check"
                concept["mastered"] = False
                concept["mastered_at"] = None
                concept["material_hash"] = session["material_hash"]
                concept["outline_revision"] = int(session["outline_revision"])
                concept["question_id"] = question_id
                concept["actual_answer"] = answer
                concept["answer_sha256"] = hashlib.sha256(answer.encode("utf-8")).hexdigest()
                concept["citation_evidence"] = list(evaluation["source_citations"])
                concept["independent_check"] = False
                concept["check_kind"] = check_kind
                concept["awaiting_independent_check"] = True
                concept["tutor_stance"] = "independent_application"
                tutor_guidance = build_study_tutor_guidance(
                    mode=mode,
                    stuck_count=0,
                    user_text=None,
                    turn_context=turn_context,
                    prior_questions=prior_prompts,
                    lesson=lesson,
                    concept=concept,
                    question=active_q,
                )
                tutor_guidance["tutor_stance"] = "independent_application"
                tutor_guidance["next_step"] = "independent_application"
        else:
            if concept.get("mastered") or concept.get("status") == "mastered":
                self._invalidate_concept(
                    session,
                    concept,
                    reason=(
                        str(active_q.get("stale_reason") or "material_changed")
                        if is_stale
                        else "counter_evidence"
                    ),
                    now=evaluated_at,
                    details={"attempt_id": attempt_id, "question_id": question_id},
                )
            elif not is_stale and concept.get("status") == "unverified":
                concept["status"] = "in_progress"

            if not is_stale:
                concept["stuck_count"] = int(concept.get("stuck_count", 0)) + 1
            tutor_guidance = build_study_tutor_guidance(
                mode=mode,
                stuck_count=int(concept.get("stuck_count", 0)),
                user_text=answer,
                turn_context=turn_context,
                prior_questions=prior_prompts,
                lesson=lesson,
                concept=concept,
                question=active_q,
            )
            concept["tutor_stance"] = tutor_guidance["tutor_stance"]
            concept["question_id"] = question_id
            concept["actual_answer"] = answer
            concept["answer_sha256"] = hashlib.sha256(answer.encode("utf-8")).hexdigest()
            concept["citation_evidence"] = list(evaluation["source_citations"])
            concept["independent_check"] = False
            concept["check_kind"] = check_kind
            if tutor_guidance["reveals_scaffold"]:
                concept["awaiting_independent_check"] = True
                if question_id not in concept["scaffolded_question_ids"]:
                    concept["scaffolded_question_ids"].append(question_id)

        evidence_record = {
            "attempt": attempt_num,
            "attempt_id": attempt_id,
            "question_id": question_id,
            "section_id": sec_id,
            "concept_id": target_cid,
            "material_hash": session["material_hash"],
            "outline_revision": int(session["outline_revision"]),
            "actual_answer": answer,
            "answer_sha256": hashlib.sha256(answer.encode("utf-8")).hexdigest(),
            "score": evaluation["score"],
            "pass_threshold": evaluation["pass_threshold"],
            "passed": bool(evaluation["passed"]) and not is_stale,
            "raw_rubric_passed": bool(evaluation["passed"]),
            "stale_question": is_stale,
            "independent_check": is_independent_check,
            "check_kind": check_kind,
            "matched_criteria": evaluation["matched_criteria"],
            "missing_criteria": evaluation["missing_criteria"],
            "feedback": (
                "Question is bound to a superseded material or outline revision; rebuild lesson and ask a fresh question."
                if is_stale
                else evaluation["feedback"]
            ),
            "citation_evidence": list(evaluation["source_citations"]),
            "source_citations": list(evaluation["source_citations"]),
            "tutor_stance": concept["tutor_stance"],
            "policy_approach": tutor_guidance["approach"],
            "policy_mode": tutor_guidance["mode"],
            "stuck_count": concept["stuck_count"],
            "tutor_metadata": evaluation["tutor_metadata"],
            "evaluated_at": evaluated_at,
        }
        concept["attempt_count"] = int(concept.get("attempt_count", 0)) + 1
        concept["last_attempt_id"] = attempt_id
        concept.setdefault("evidence_history", []).append(copy.deepcopy(evidence_record))
        session["assessment_history"].append(evidence_record)
        session["tutor_metadata"] = evaluation["tutor_metadata"]

        self._recompute_mastery_state(session)
        state_path, _ = self._save_session(session)
        return {
            "session_id": session["session_id"],
            "status": session["status"],
            "read_completed": session["read_completed"],
            "all_sections_read": session["all_sections_read"],
            "mastered": session["mastered"],
            "mastered_at": session["mastered_at"],
            "concept_id": target_cid,
            "independent_check": is_independent_check,
            "stale_question": is_stale,
            "material_hash": session["material_hash"],
            "outline_revision": session["outline_revision"],
            "tutor_stance": concept["tutor_stance"],
            "tutor_guidance": tutor_guidance,
            "concept_mastery": copy.deepcopy(concept),
            "section_mastery": copy.deepcopy(session["section_mastery"]),
            "mastery_summary": copy.deepcopy(session["mastery_summary"]),
            "evaluation": evidence_record,
            "tutor_metadata": evaluation["tutor_metadata"],
            "state_path": str(state_path),
        }

    def get_progress(self, *, session_id: str) -> dict[str, Any]:
        session = self._load_session(session_id)
        changed = self._reconcile_source_material_changes(session)
        self._recompute_mastery_state(session)
        if changed:
            self._save_session(session)
        state_path = self.store.resolve_path(*self._session_segments(session_id))
        return {
            "session_id": session["session_id"],
            "status": session["status"],
            "read_completed": session["read_completed"],
            "all_sections_read": session["all_sections_read"],
            "mastered": session["mastered"],
            "mastered_at": session["mastered_at"],
            "material_hash": session["material_hash"],
            "outline_revision": session["outline_revision"],
            "outline": session["outline"],
            "lessons_built": sorted(session["lessons"].keys()),
            "section_reading": copy.deepcopy(session["section_reading"]),
            "read_history": list(session["read_history"]),
            "concept_mastery": copy.deepcopy(session["concept_mastery"]),
            "section_mastery": copy.deepcopy(session["section_mastery"]),
            "mastery_summary": copy.deepcopy(session["mastery_summary"]),
            "recheck_history": list(session["recheck_history"]),
            "material_history": list(session["material_history"]),
            "active_section_id": session["active_section_id"],
            "active_question_id": (
                session["active_question"]["question_id"]
                if isinstance(session.get("active_question"), dict)
                else None
            ),
            "assessment_attempts": len(session["assessment_history"]),
            "assessment_history": list(session["assessment_history"]),
            "source_files": list(session["source_files"]),
            "policy_schema_version": w10_mode_policy.POLICY_SCHEMA_VERSION,
            "tutor_metadata": session["tutor_metadata"],
            "state_path": str(state_path),
        }


@dataclass
class LearningWorkflowSession:
    """Authoritative runtime handle for invoking Learning MCP tools via W05 + W07."""

    manager: CanonicalMcpManager
    authority: HostAuthorityAdapter
    host_ref: str
    host_identity: HostIdentityRef
    installation_id: str
    generation: int
    owner_key: OwnerKey
    grants: dict[str, tuple[CapabilityGrant, str]]
    session_id: str = "sess-learning"
    run_id: str = "run-learning"
    _seq: int = 0

    def call_tool(
        self,
        raw_tool_name: str,
        arguments: Mapping[str, Any],
    ) -> tuple[dict[str, Any], PluginInvocationResult, PluginUiEvent]:
        if raw_tool_name not in self.grants:
            raise PluginContractError("E_GRANT_DENIED", f"No active grant for Learning tool {raw_tool_name!r}")
        grant, grant_ref = self.grants[raw_tool_name]
        binding = PluginCapabilityBinding(
            host_identity=self.host_identity,
            installation_id=self.installation_id,
            plugin_id=LEARNING_PLUGIN_ID,
            version=LEARNING_VERSION,
            generation=self.generation,
            raw_provider_id=LEARNING_PROVIDER_ID,
            raw_server_id=LEARNING_SERVER_ID,
            raw_tool_name=raw_tool_name,
            display_alias=f"learning.{raw_tool_name}",
        )
        authorized = self.authority.authorize_capability_call(
            self.host_ref,
            binding,
            grant_ref=grant_ref,
            model_args=arguments,
            required_scope="tool.invoke",
        )
        inv_ctx = McpInvocationContext(
            binding=binding,
            grant=authorized.grant,
            current_host_identity=authorized.host_identity,
            current_installation_generation=self.generation,
            required_scope="tool.invoke",
            session_id=self.session_id,
            run_id=self.run_id,
            mutating=False,
        )
        raw_res = self.manager.call_tool(
            owner_key=self.owner_key,
            raw_provider_id=LEARNING_PROVIDER_ID,
            raw_server_id=LEARNING_SERVER_ID,
            raw_tool_name=raw_tool_name,
            arguments=authorized.clean_args,
            invocation_context=inv_ctx,
        )
        payload = extract_mcp_structured_payload(raw_res)
        inv_result = PluginInvocationResult(
            schema_version=CONTRACT_VERSION,
            capability_protocol="capability/v1",
            plugin_id=LEARNING_PLUGIN_ID,
            version=LEARNING_VERSION,
            installation_id=self.installation_id,
            generation=self.generation,
            raw_provider_id=LEARNING_PROVIDER_ID,
            raw_server_id=LEARNING_SERVER_ID,
            raw_tool_name=raw_tool_name,
            status="ok",
            transport_ok=True,
            data=payload,
            evidence_refs=(payload["state_path"],) if payload.get("state_path") else (),
            gaps=(),
            usage_refs=(),
            job_ref=payload.get("session_id"),
        )
        self._seq += 1
        ui_event = PluginUiEvent(
            contract=MIMI_UI_CONTRACT,
            type="tool.status",
            session_id=self.session_id,
            run_id=self.run_id,
            activity_id=f"act-learn-{self._seq}",
            plugin_id=LEARNING_PLUGIN_ID,
            version=LEARNING_VERSION,
            tool_name=raw_tool_name,
            generation=self.generation,
            status="ok",
            payload={
                "learning_session_id": payload.get("session_id"),
                "learning_status": payload.get("status"),
                "mastered": payload.get("mastered"),
            },
            seq=self._seq,
        )
        return payload, inv_result, ui_event

    def dispose(self) -> None:
        self.manager.dispose_server(self.owner_key)


def mount_learning_mcp_session(
    *,
    manager: CanonicalMcpManager,
    authority: HostAuthorityAdapter,
    host_ref: str,
    state_root: str | Path,
    allowed_roots: Sequence[str | Path],
    installation_id: str = "inst-learning-1",
    scope_key: str = "scope-learning",
    connection_key: str = "conn-learning-stdio",
    tutor_endpoint_url: str | None = None,
    tutor_model: str | None = None,
    tutor_api_key: str | None = None,
    python_executable: str | None = None,
    session_id: str = "sess-learning",
    run_id: str = "run-learning",
) -> LearningWorkflowSession:
    """Register, authorize, and connect the real stdio Learning MCP server via W05 + W07."""
    descriptor = build_learning_plugin_descriptor()
    existing_inst = authority.get_installation(installation_id)
    if existing_inst is None:
        authority.register_installation(
            installation_id=installation_id,
            plugin_id=descriptor.plugin_id,
            version=descriptor.version,
            generation=1,
            enabled=False,
        )
        inst = authority.enable_plugin(host_ref, installation_id=installation_id, grant_approved=True)
    elif not existing_inst.enabled:
        inst = authority.enable_plugin(host_ref, installation_id=installation_id, grant_approved=True)
    else:
        inst = existing_inst

    grants: dict[str, tuple[CapabilityGrant, str]] = {}
    host_identity: HostIdentityRef | None = None
    for cap in descriptor.capabilities:
        grant, grant_ref = authority.issue_grant(
            host_ref,
            installation_id=inst.installation_id,
            raw_provider_id=LEARNING_PROVIDER_ID,
            raw_server_id=LEARNING_SERVER_ID,
            raw_tool_name=cap.raw_name,
            scopes=("tool.invoke", "fs.read"),
            grant_approved=True,
        )
        grants[cap.raw_name] = (grant, grant_ref)
        host_identity = grant.host_identity

    assert host_identity is not None
    py_exe = python_executable or sys.executable
    cmd = [
        py_exe,
        str(LEARNING_SERVER_SCRIPT),
        "--state-root",
        str(Path(os.path.realpath(str(state_root)))),
    ]
    for root in allowed_roots:
        cmd.extend(["--allowed-root", str(Path(os.path.realpath(str(root))))])
    if tutor_endpoint_url and tutor_model:
        cmd.extend(["--tutor-endpoint", tutor_endpoint_url, "--tutor-model", tutor_model])

    extra_env = {"LEARNING_TUTOR_API_KEY": tutor_api_key} if tutor_api_key else None

    cfg = McpServerConfig(
        scope_key=scope_key,
        connection_key=connection_key,
        raw_provider_id=LEARNING_PROVIDER_ID,
        raw_server_id=LEARNING_SERVER_ID,
        transport="stdio",
        command=tuple(cmd),
        env=extra_env,
        display_alias="learning",
        enabled=True,
        active_grant=True,
        package_state="installed_disabled",
        generation=inst.generation,
    )
    status = manager.register_server(cfg, auto_connect=True)
    if status.runtime_state != "ready":
        raise PluginContractError(
            "E_HEALTH_FAILED",
            f"Learning MCP server failed readiness gate (state={status.runtime_state})",
        )

    return LearningWorkflowSession(
        manager=manager,
        authority=authority,
        host_ref=host_ref,
        host_identity=host_identity,
        installation_id=inst.installation_id,
        generation=inst.generation,
        owner_key=cfg.owner_key,
        grants=grants,
        session_id=session_id,
        run_id=run_id,
    )
