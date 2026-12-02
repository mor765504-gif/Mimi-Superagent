"""Deterministic 7x24 maintenance trigger, deduplication, and circuit-breaker daemon.

Integrates with existing RoutineFeatures / Store / T0UnifiedController contracts:
- Zero second SQLite ledger (optional KB lookup opens maintenance.sqlite3 read-only).
- Zero second scheduler (processes explicit cycles / routine callbacks synchronously).
- Idle zero-token guard: healthy/empty/deduplicated/blocked cycles make zero LLM calls.
- Fingerprint deduplication: prevents duplicate task creation for the same defect.
- 2-round same-cause circuit breaker: blocks a lane (`BLOCKED`) after 2 rounds with
  the same cause and no new evidence.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
from typing import Any, Callable, Iterable, Mapping, Sequence

try:
    from assisthub_core.clock import BusinessClock, coerce_business_clock
except ModuleNotFoundError:  # pragma: no cover - fallback when repo root only is on sys.path
    from core.assisthub_core.clock import BusinessClock, coerce_business_clock


TRIGGER_KINDS = frozenset(('health_probe', 'upstream_delta', 'regression_check'))
DEFAULT_CADENCE_SECONDS: dict[str, int] = {
    'health_probe': 600,       # 10 minutes (within 5-15 min policy)
    'upstream_delta': 3600,    # 1 hour
    'regression_check': 86400, # 24 hours (nightly)
}

DEFAULT_EXCLUDED_CONTEXT_PREFIXES: tuple[str, ...] = (
    'incoming/',
    'projects/',
    'research/',
    'materials/',
    'docs/history/',
)
DEFAULT_EXCLUDED_PATH_PARTS: tuple[str, ...] = ('evidence',)
HISTORICAL_RESEARCH_AUTHORIZED_SCOPE = 'historical_research_authorized'
_UNAUTHORIZED_SCOPE_TOKENS = frozenset((
    'unauthorized',
    'denied',
    'none',
    'unprivileged',
    'default_workspace',
    'default_agent',
    'readonly_workspace',
    'untrusted',
    'historical_research_unauthorized',
))


def _normalize_rel_path(rel_path: str) -> str:
    clean = str(rel_path or '').strip().replace('\\', '/')
    while clean.startswith('./'):
        clean = clean[2:]
    return clean.lstrip('/')


def is_path_excluded_from_default_context(rel_path: str) -> bool:
    """Return True if `rel_path` belongs to retired/archived/independent-project or evidence trees (RET10)."""
    norm = _normalize_rel_path(rel_path)
    if not norm:
        return False
    for prefix in DEFAULT_EXCLUDED_CONTEXT_PREFIXES:
        bare = prefix.rstrip('/')
        if norm == bare or norm.startswith(prefix):
            return True
    parts = [part for part in norm.split('/') if part]
    return any(part in DEFAULT_EXCLUDED_PATH_PARTS for part in parts)


def filter_default_workspace_paths(paths: Sequence[str]) -> list[str]:
    """Exclude retired, archived, independent-project, and evidence paths from default workspace context (RET10)."""
    return [str(p) for p in paths if not is_path_excluded_from_default_context(str(p))]


def build_default_workspace_context(
    paths: Sequence[str],
    *,
    active_rule_paths: Sequence[str] = (),
) -> dict[str, Any]:
    """Build a default workspace and active-rule path view excluding retired/archived trees (RET10)."""
    all_paths = [str(p) for p in paths]
    all_rules = [str(p) for p in active_rule_paths]
    included_paths = filter_default_workspace_paths(all_paths)
    excluded_paths = [p for p in all_paths if is_path_excluded_from_default_context(p)]
    included_rules = filter_default_workspace_paths(all_rules)
    excluded_rules = [p for p in all_rules if is_path_excluded_from_default_context(p)]
    return {
        'isolation_enforced': True,
        'excluded_prefixes': DEFAULT_EXCLUDED_CONTEXT_PREFIXES,
        'excluded_path_parts': DEFAULT_EXCLUDED_PATH_PARTS,
        'included_paths': included_paths,
        'excluded_paths': excluded_paths,
        'included_rule_paths': included_rules,
        'excluded_rule_paths': excluded_rules,
    }


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


@dataclass(frozen=True, kw_only=True)
class MaintenanceSignal:
    """Single deterministic observation from a probe, upstream check, or regression run."""

    trigger_kind: str
    source_id: str
    component: str
    ok: bool
    defect_code: str = ''
    summary: str = ''
    evidence_hash: str = ''
    lane: str = 'maintenance'
    observed_at: float = field(default_factory=time.time)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.trigger_kind not in TRIGGER_KINDS:
            raise ValueError(f'unsupported trigger_kind: {self.trigger_kind!r}')
        if not isinstance(self.source_id, str) or not self.source_id.strip():
            raise ValueError('source_id_required')
        if not isinstance(self.component, str) or not self.component.strip():
            raise ValueError('component_required')
        if not isinstance(self.ok, bool):
            raise ValueError('ok_must_be_bool')
        if not self.ok and not (self.defect_code.strip() or self.summary.strip()):
            raise ValueError('failing_signal_requires_defect_code_or_summary')


def compute_defect_fingerprint(signal: MaintenanceSignal) -> str:
    """Stable SHA-256 fingerprint across trigger kind, component, and defect code."""
    payload = {
        'trigger_kind': signal.trigger_kind,
        'component': signal.component.strip(),
        'defect_code': signal.defect_code.strip() or signal.summary.strip(),
    }
    return _sha256_text(_canonical_json(payload))


def compute_evidence_hash(signal: MaintenanceSignal) -> str:
    """Digest of observed failure evidence to detect same-cause rounds without new evidence."""
    if signal.evidence_hash.strip():
        return signal.evidence_hash.strip()
    return _sha256_text(_canonical_json({
        'defect_code': signal.defect_code.strip(),
        'summary': signal.summary.strip(),
        'metadata': dict(signal.metadata),
    }))


@dataclass
class DefectRecord:
    """In-memory projection of an active or circuit-broken defect fingerprint."""

    fingerprint: str
    lane: str
    component: str
    defect_code: str
    rounds: int = 0
    last_evidence_hash: str = ''
    last_cycle_id: str | None = None
    status: str = 'OPEN'  # OPEN | TRIAGE_UNKNOWN | DISPATCHED | BLOCK_PENDING | BLOCKED | RESOLVED
    task_id: str | None = None
    last_observed_at: float = 0.0
    blocked_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            'fingerprint': self.fingerprint,
            'lane': self.lane,
            'component': self.component,
            'defect_code': self.defect_code,
            'rounds': self.rounds,
            'last_evidence_hash': self.last_evidence_hash,
            'last_cycle_id': self.last_cycle_id,
            'status': self.status,
            'task_id': self.task_id,
            'last_observed_at': self.last_observed_at,
            'blocked_reason': self.blocked_reason,
        }


class KBContextError(ValueError):
    """Raised when KB evidence cannot be grounded safely (missing full archive, unreadable DB, or scope mismatch)."""


_STOP_TOKENS = frozenset((
    'py', 'ts', 'js', 'json', 'md', 'txt', 'yaml', 'yml', 'sql', 'sqlite3',
    'the', 'and', 'for', 'with', 'from', 'that', 'this', 'into', 'when', 'after',
    'before', 'not', 'none', 'null', 'true', 'false', 'error', 'fail', 'failed',
    'open', 'close', 'handle', 'leaves', 'issue', 'check', 'run',
))


def _extract_search_tokens(
    component: str | None = None,
    query_text: str | None = None,
    defect_code: str | None = None,
) -> list[str]:
    """Extract normalized, FTS5-safe search tokens preserving exact record/risk/seed IDs."""
    seen: set[str] = set()
    ordered: list[str] = []

    def _add(tok: str) -> None:
        clean = tok.strip()
        if not clean:
            return
        low = clean.lower()
        if low in seen or low in _STOP_TOKENS:
            return
        seen.add(low)
        ordered.append(clean)

    for raw, is_code in ((component, False), (query_text, False), (defect_code, True)):
        if not raw or not isinstance(raw, str):
            continue
        text = raw.strip()
        if not text:
            continue
        # Preserve exact risk IDs like H01 or seed IDs like R03 if embedded in codes like H01_TRANSPORT_LEAK
        for m in re.findall(r'\b(?:[ABC]:[A-Za-z0-9_-]+|H\d{2}|R\d{2}|MR-[A-Z]+-\d{2}|PATCH-\d{2}|FP\d{2}|P\d{2})\b', text):
            _add(m)
        # Split into alphanumeric/CJK segments for safe FTS5 and LIKE matching
        for part in re.findall(r'[A-Za-z0-9_\u4e00-\u9fff]+', text):
            if is_code and '_' in part:
                for sub in part.split('_'):
                    if len(sub) >= 2:
                        _add(sub)
            elif len(part) >= 2:
                _add(part)
    return ordered


def _parse_scope_policy(allowed_scope: Mapping[str, Any] | Sequence[str] | str | None) -> dict[str, Any]:
    """Normalize caller scope constraints for read-only KB queries."""
    if allowed_scope is None:
        return {'constrained': False, 'historical_research_authorized': False}
    if isinstance(allowed_scope, Mapping):
        if allowed_scope.get('kb_access') is False or allowed_scope.get('allow_kb') is False:
            return {'constrained': True, 'deny_all': True, 'reason': 'kb_access_denied', 'historical_research_authorized': False}
        if allowed_scope.get('historical_research') is False or allowed_scope.get('allow_historical_research') is False:
            return {'constrained': True, 'deny_all': True, 'reason': 'historical_research_denied', 'historical_research_authorized': False}
        allowed_projects_raw = allowed_scope.get('allowed_projects')
        if allowed_projects_raw is None and 'projects' in allowed_scope:
            allowed_projects_raw = allowed_scope.get('projects')
        allowed_projects: set[str] | None = None
        if allowed_projects_raw is not None:
            if isinstance(allowed_projects_raw, str):
                allowed_projects = {allowed_projects_raw.strip().lower()} if allowed_projects_raw.strip() else set()
            else:
                allowed_projects = {str(p).strip().lower() for p in allowed_projects_raw if str(p).strip()}
            if len(allowed_projects) == 0:
                return {'constrained': True, 'deny_all': True, 'reason': 'empty_allowed_projects', 'historical_research_authorized': False}

        allowed_rounds_raw = allowed_scope.get('allowed_rounds')
        if allowed_rounds_raw is None and 'rounds' in allowed_scope:
            allowed_rounds_raw = allowed_scope.get('rounds')
        allowed_rounds: set[str] | None = None
        if allowed_rounds_raw is not None:
            allowed_rounds = {str(r).strip().upper() for r in allowed_rounds_raw if str(r).strip()}
            if len(allowed_rounds) == 0:
                return {'constrained': True, 'deny_all': True, 'reason': 'empty_allowed_rounds', 'historical_research_authorized': False}

        caller_scopes: set[str] = set()
        for key in ('scope', 'tenant', 'principal'):
            val = allowed_scope.get(key)
            if isinstance(val, str) and val.strip():
                caller_scopes.add(val.strip().lower())
        for key in ('scopes', 'allowed_scopes'):
            vals = allowed_scope.get(key)
            if isinstance(vals, Iterable) and not isinstance(vals, (str, bytes)):
                caller_scopes.update(str(v).strip().lower() for v in vals if str(v).strip())

        if caller_scopes & _UNAUTHORIZED_SCOPE_TOKENS:
            return {
                'constrained': True,
                'deny_all': True,
                'reason': f'unauthorized_scope:{sorted(caller_scopes & _UNAUTHORIZED_SCOPE_TOKENS)[0]}',
                'historical_research_authorized': False,
            }

        historical_authorized = bool(
            allowed_scope.get('historical_research_authorized') is True
            or HISTORICAL_RESEARCH_AUTHORIZED_SCOPE in caller_scopes
        )

        requested_projects: set[str] = set()
        for key in ('requested_project', 'project'):
            val = allowed_scope.get(key)
            if isinstance(val, str) and val.strip():
                requested_projects.add(val.strip().lower())
        vals = allowed_scope.get('requested_projects')
        if isinstance(vals, Iterable) and not isinstance(vals, (str, bytes)):
            requested_projects.update(str(v).strip().lower() for v in vals if str(v).strip())

        return {
            'constrained': True,
            'deny_all': False,
            'historical_research_authorized': historical_authorized,
            'allowed_projects': allowed_projects,
            'allowed_rounds': allowed_rounds,
            'caller_scopes': caller_scopes,
            'requested_projects': requested_projects,
        }

    if isinstance(allowed_scope, str):
        tok = allowed_scope.strip().lower()
        if not tok:
            return {'constrained': True, 'deny_all': True, 'reason': 'empty_scope', 'historical_research_authorized': False}
        if tok == '*':
            return {'constrained': False, 'historical_research_authorized': False}
        if tok == HISTORICAL_RESEARCH_AUTHORIZED_SCOPE:
            return {
                'constrained': True,
                'deny_all': False,
                'historical_research_authorized': True,
                'allowed_projects': None,
                'allowed_rounds': None,
                'caller_scopes': {tok},
                'requested_projects': set(),
            }
        if tok in _UNAUTHORIZED_SCOPE_TOKENS:
            return {'constrained': True, 'deny_all': True, 'reason': f'unauthorized_scope:{tok}', 'historical_research_authorized': False}
        return {
            'constrained': True,
            'deny_all': False,
            'historical_research_authorized': False,
            'allowed_projects': {tok},
            'allowed_rounds': None,
            'caller_scopes': {tok},
            'requested_projects': set(),
        }

    if isinstance(allowed_scope, Iterable):
        items = {str(x).strip().lower() for x in allowed_scope if str(x).strip()}
        if not items:
            return {'constrained': True, 'deny_all': True, 'reason': 'empty_allowed_scope', 'historical_research_authorized': False}
        if '*' in items:
            return {'constrained': False, 'historical_research_authorized': HISTORICAL_RESEARCH_AUTHORIZED_SCOPE in items}
        if items & _UNAUTHORIZED_SCOPE_TOKENS:
            return {
                'constrained': True,
                'deny_all': True,
                'reason': f'unauthorized_scope:{sorted(items & _UNAUTHORIZED_SCOPE_TOKENS)[0]}',
                'historical_research_authorized': False,
            }
        if items == {HISTORICAL_RESEARCH_AUTHORIZED_SCOPE}:
            return {
                'constrained': True,
                'deny_all': False,
                'historical_research_authorized': True,
                'allowed_projects': None,
                'allowed_rounds': None,
                'caller_scopes': items,
                'requested_projects': set(),
            }
        return {
            'constrained': True,
            'deny_all': False,
            'historical_research_authorized': HISTORICAL_RESEARCH_AUTHORIZED_SCOPE in items,
            'allowed_projects': items - {HISTORICAL_RESEARCH_AUTHORIZED_SCOPE},
            'allowed_rounds': None,
            'caller_scopes': items,
            'requested_projects': set(),
        }

    return {'constrained': True, 'deny_all': True, 'reason': 'invalid_scope_type', 'historical_research_authorized': False}


def _project_allowed(project: str | None, allowed_projects: set[str] | None) -> bool:
    if allowed_projects is None or '*' in allowed_projects:
        return True
    proj_low = (project or '').strip().lower()
    if not proj_low:
        return False
    return proj_low in allowed_projects


def _extract_raw_fields(raw_json_str: str | None, title_fallback: str | None, category_fallback: str | None) -> dict[str, Any]:
    """Extract normalized symptom/mechanism/fix/excerpt fields from RAW_VERIFIED JSON."""
    if not raw_json_str:
        return {
            'raw_verified': False,
            'symptom': title_fallback or '',
            'mechanism': '',
            'fix': '',
            'proposed_regression': '',
            'raw_excerpt': None,
        }
    try:
        parsed = json.loads(raw_json_str)
    except ValueError:
        return {
            'raw_verified': False,
            'symptom': title_fallback or '',
            'mechanism': '',
            'fix': '',
            'proposed_regression': '',
            'raw_excerpt': None,
        }
    sr = parsed.get('source_record') if isinstance(parsed, dict) and isinstance(parsed.get('source_record'), dict) else (parsed if isinstance(parsed, dict) else {})
    symptom = str(sr.get('symptom') or sr.get('title') or title_fallback or '').strip()
    raw_mech = sr.get('mechanism') or sr.get('root_cause_or_mechanism') or sr.get('root_cause') or ''
    if isinstance(raw_mech, dict):
        mechanism = str(raw_mech.get('detail') or raw_mech.get('description') or _canonical_json(raw_mech)).strip()
    else:
        mechanism = str(raw_mech).strip()
    fix = str(sr.get('fix_text') or sr.get('fix') or '').strip()
    proposed_reg = str(sr.get('proposed_regression') or sr.get('regression_test') or sr.get('regression') or '').strip()

    excerpt_parts = []
    if symptom:
        excerpt_parts.append(f'symptom={symptom}')
    if mechanism:
        excerpt_parts.append(f'mechanism={mechanism}')
    if fix:
        excerpt_parts.append(f'fix={fix}')
    raw_excerpt = ' | '.join(excerpt_parts)[:420] if excerpt_parts else _canonical_json(sr)[:420]
    return {
        'raw_verified': True,
        'symptom': symptom,
        'mechanism': mechanism,
        'fix': fix,
        'proposed_regression': proposed_reg,
        'raw_excerpt': raw_excerpt,
    }


def _empty_kb_response(
    *,
    query_status: str,
    metadata: dict[str, str] | None = None,
    error: str | None = None,
    historical_research_authorized: bool = False,
) -> dict[str, Any]:
    meta = dict(metadata or {})
    out: dict[str, Any] = {
        'query_status': query_status,
        'import_mode': meta.get('import_mode', 'UNKNOWN'),
        'metadata': meta,
        'archive_rounds': {},
        'inventory_counts': {},
        'historical_research_authorized': historical_research_authorized,
        'matching_evidence': [],
        'matching_seeds': [],
        'matching_risks': [],
        'source_urls': [],
        'source_url_details': [],
    }
    if error:
        out['error'] = error
    return out


def query_kb_readonly(
    kb_path: Path,
    *,
    component: str | None = None,
    query_text: str | None = None,
    defect_code: str | None = None,
    allowed_scope: Mapping[str, Any] | Sequence[str] | str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """Read-only lookup of maintenance KB across metadata, FTS/evidence, seeds, sources, applicability, and risks.

    Strictly opens SQLite with `?mode=ro`, distinguishes `'OK_MATCHED'` / `'OK_EMPTY'` /
    `'ERROR_UNREADABLE'` / `'ERROR_SCOPE_DENIED'`, and enforces `allowed_scope` without leaking
    restricted records.
    """
    scope_policy = _parse_scope_policy(allowed_scope)
    max_rows = max(1, int(limit))

    try:
        resolved = Path(kb_path).expanduser().resolve(strict=True)
        if not resolved.is_file():
            return _empty_kb_response(
                query_status='ERROR_UNREADABLE',
                error=f'kb_not_a_file:{resolved}',
            )
        conn = sqlite3.connect(resolved.as_uri() + '?mode=ro', uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
    except (OSError, sqlite3.Error, ValueError) as exc:
        return _empty_kb_response(
            query_status='ERROR_UNREADABLE',
            error=f'{type(exc).__name__}:{exc}',
        )

    try:
        try:
            meta = {r['key']: r['value'] for r in conn.execute('SELECT key, value FROM metadata').fetchall()}
        except sqlite3.Error as exc:
            return _empty_kb_response(
                query_status='ERROR_UNREADABLE',
                error=f'{type(exc).__name__}:{exc}',
            )

        historical_authorized = bool(scope_policy.get('historical_research_authorized'))
        if scope_policy.get('constrained'):
            if scope_policy.get('deny_all'):
                return _empty_kb_response(
                    query_status='ERROR_SCOPE_DENIED',
                    metadata=meta,
                    error=str(scope_policy.get('reason') or 'scope_denied'),
                    historical_research_authorized=historical_authorized,
                )
            kb_scope = (meta.get('scope') or meta.get('allowed_scope') or meta.get('tenant') or '').strip().lower()
            kb_visibility = (meta.get('visibility') or '').strip().lower()
            caller_scopes = scope_policy.get('caller_scopes') or set()
            if kb_scope and caller_scopes and kb_scope not in caller_scopes and '*' not in caller_scopes:
                return _empty_kb_response(
                    query_status='ERROR_SCOPE_DENIED',
                    metadata=meta,
                    error=f'scope_mismatch:kb={kb_scope}',
                    historical_research_authorized=historical_authorized,
                )
            if kb_visibility == 'private' and ('public' in caller_scopes and 'private' not in caller_scopes and not (kb_scope and kb_scope in caller_scopes)):
                return _empty_kb_response(
                    query_status='ERROR_SCOPE_DENIED',
                    metadata=meta,
                    error='private_kb_scope_denied',
                    historical_research_authorized=historical_authorized,
                )
            allowed_projects = scope_policy.get('allowed_projects')
            requested_projects = scope_policy.get('requested_projects') or set()
            if allowed_projects is not None and '*' not in allowed_projects:
                for req_p in requested_projects:
                    if req_p not in allowed_projects:
                        return _empty_kb_response(
                            query_status='ERROR_SCOPE_DENIED',
                            metadata=meta,
                            error=f'requested_project_denied:{req_p}',
                            historical_research_authorized=historical_authorized,
                        )
                if component and component.strip():
                    comp_low = component.strip().lower()
                    matched_proj = conn.execute(
                        'SELECT DISTINCT project FROM evidence_record WHERE lower(project) = ? LIMIT 1',
                        (comp_low,),
                    ).fetchone()
                    if matched_proj is not None and comp_low not in allowed_projects:
                        return _empty_kb_response(
                            query_status='ERROR_SCOPE_DENIED',
                            metadata=meta,
                            error=f'project_outside_allowed_scope:{matched_proj["project"]}',
                            historical_research_authorized=historical_authorized,
                        )

        rounds_by_id: dict[str, dict[str, Any]] = {}
        try:
            for r in conn.execute('SELECT round_id, filename, sha256, expected_count FROM archive_round').fetchall():
                rounds_by_id[str(r['round_id'])] = {
                    'round_id': str(r['round_id']),
                    'filename': str(r['filename']),
                    'sha256': str(r['sha256']),
                    'expected_count': int(r['expected_count']),
                }
        except sqlite3.Error:
            rounds_by_id = {}

        inventory_counts: dict[str, int] = {}
        try:
            inventory_counts = {
                'evidence_records': int(conn.execute('SELECT COUNT(*) FROM evidence_record').fetchone()[0]),
                'raw_verified_records': int(
                    conn.execute("SELECT COUNT(*) FROM evidence_record WHERE availability = 'RAW_VERIFIED' AND raw_json IS NOT NULL").fetchone()[0]
                ),
                'source_urls': int(conn.execute('SELECT COUNT(*) FROM source_url').fetchone()[0]),
                'record_source_links': int(conn.execute('SELECT COUNT(*) FROM record_source').fetchone()[0]),
            }
        except sqlite3.Error:
            inventory_counts = {}

        tokens = _extract_search_tokens(component, query_text, defect_code)
        if not tokens:
            out_empty = _empty_kb_response(
                query_status='OK_EMPTY',
                metadata=meta,
                historical_research_authorized=historical_authorized,
            )
            out_empty['archive_rounds'] = rounds_by_id
            out_empty['inventory_counts'] = inventory_counts
            return out_empty

        candidate_scores: dict[str, int] = {}
        fts_hits: set[str] = set()

        # 1. Search evidence_fts (safe quoted tokens joined by OR)
        fts_terms = [f'"{tok}"' for tok in tokens[:12] if re.fullmatch(r'[A-Za-z0-9_\u4e00-\u9fff]+', tok)]
        if fts_terms:
            fts_query = ' OR '.join(fts_terms)
            try:
                fts_rows = conn.execute(
                    'SELECT record_key FROM evidence_fts WHERE evidence_fts MATCH ? LIMIT ?',
                    (fts_query, max_rows * 6),
                ).fetchall()
                for row in fts_rows:
                    rk = row['record_key']
                    fts_hits.add(rk)
                    candidate_scores[rk] = candidate_scores.get(rk, 0) + 2
            except sqlite3.Error:
                pass

        # 2. Search evidence_record directly (including raw_json when RAW_VERIFIED)
        for tok in tokens[:10]:
            like_pat = f'%{tok}%'
            ev_rows = conn.execute(
                'SELECT record_key, availability FROM evidence_record '
                'WHERE record_key LIKE ? OR project LIKE ? OR category LIKE ? OR title LIKE ? '
                "OR (availability = 'RAW_VERIFIED' AND raw_json LIKE ?) "
                'LIMIT ?',
                (like_pat, like_pat, like_pat, like_pat, like_pat, max_rows * 6),
            ).fetchall()
            for row in ev_rows:
                rk = row['record_key']
                candidate_scores[rk] = candidate_scores.get(rk, 0) + 1

        # 3. Search regression_seed + link via seed_evidence
        seed_where = ' OR '.join(
            '(seed_id LIKE ? OR title LIKE ? OR owner LIKE ? OR stimulus LIKE ? OR assertion LIKE ? OR observables LIKE ?)'
            for _ in tokens[:8]
        )
        seed_params: list[Any] = []
        for tok in tokens[:8]:
            lp = f'%{tok}%'
            seed_params.extend([lp, lp, lp, lp, lp, lp])
        direct_seed_rows = conn.execute(
            f'SELECT seed_id, title, owner, stimulus, assertion, observables, initial_status '
            f'FROM regression_seed WHERE {seed_where} LIMIT ?',
            (*seed_params, max_rows * 3),
        ).fetchall()
        matched_seed_ids: set[str] = {r['seed_id'] for r in direct_seed_rows}

        # Include evidence records linked from directly matched seeds
        if matched_seed_ids:
            placeholders = ','.join('?' for _ in matched_seed_ids)
            for link_row in conn.execute(
                f'SELECT seed_id, record_key FROM seed_evidence WHERE seed_id IN ({placeholders})',
                tuple(matched_seed_ids),
            ).fetchall():
                rk = link_row['record_key']
                candidate_scores[rk] = candidate_scores.get(rk, 0) + 3

        # 4. Fetch full candidate evidence records + applicability + source_urls + seed links
        allowed_projects = scope_policy.get('allowed_projects') if scope_policy.get('constrained') else None
        allowed_rounds = scope_policy.get('allowed_rounds') if scope_policy.get('constrained') else None
        denied_outside_scope = 0
        evidence_candidates: list[dict[str, Any]] = []

        if candidate_scores:
            keys_tuple = tuple(candidate_scores.keys())
            placeholders = ','.join('?' for _ in keys_tuple)
            full_rows = conn.execute(
                f'SELECT record_key, round_id, project, category, title, availability, raw_json '
                f'FROM evidence_record WHERE record_key IN ({placeholders})',
                keys_tuple,
            ).fetchall()
            app_by_key: dict[str, sqlite3.Row] = {
                r['record_key']: r
                for r in conn.execute(
                    f'SELECT record_key, target_sha, decision, reason, receipt_ref '
                    f'FROM applicability WHERE record_key IN ({placeholders})',
                    keys_tuple,
                ).fetchall()
            }
            urls_by_key: dict[str, list[tuple[str, str]]] = {}
            for r in conn.execute(
                f'SELECT rs.record_key, rs.url, su.kind FROM record_source rs '
                f'JOIN source_url su ON su.url = rs.url '
                f'WHERE rs.record_key IN ({placeholders}) ORDER BY rs.url',
                keys_tuple,
            ).fetchall():
                urls_by_key.setdefault(r['record_key'], []).append((r['url'], r['kind']))

            seeds_by_key: dict[str, list[str]] = {}
            for r in conn.execute(
                f'SELECT record_key, seed_id FROM seed_evidence WHERE record_key IN ({placeholders}) ORDER BY seed_id',
                keys_tuple,
            ).fetchall():
                seeds_by_key.setdefault(r['record_key'], []).append(r['seed_id'])

            for row in full_rows:
                rk = row['record_key']
                if allowed_projects is not None and not _project_allowed(row['project'], allowed_projects):
                    denied_outside_scope += 1
                    continue
                if allowed_rounds is not None and (row['round_id'] or '').upper() not in allowed_rounds:
                    denied_outside_scope += 1
                    continue

                extracted = _extract_raw_fields(
                    row['raw_json'] if row['availability'] == 'RAW_VERIFIED' else None,
                    row['title'],
                    row['category'],
                )
                searchable = ' '.join([
                    rk,
                    row['project'] or '',
                    row['category'] or '',
                    row['title'] or '',
                    extracted['symptom'],
                    extracted['mechanism'],
                    extracted['fix'],
                ]).lower()
                tok_hits = sum(1 for t in tokens if t.lower() in searchable)
                if tok_hits == 0 and rk not in fts_hits and rk not in seeds_by_key:
                    continue
                score = tok_hits * 3 + (2 if rk in fts_hits else 0) + (2 if rk in seeds_by_key else 0)

                app_row = app_by_key.get(rk)
                app_reason = app_row['reason'] if app_row else None
                disposition = None
                if isinstance(app_reason, str) and app_reason.strip().startswith('{'):
                    try:
                        parsed_reason = json.loads(app_reason)
                        if isinstance(parsed_reason, dict):
                            disposition = parsed_reason.get('disposition')
                    except ValueError:
                        disposition = None

                rec_urls = urls_by_key.get(rk, [])
                round_id_str = str(row['round_id'] or '')
                round_info = rounds_by_id.get(round_id_str, {'round_id': round_id_str, 'filename': '', 'sha256': '', 'expected_count': 0})
                is_raw_verified = bool(row['availability'] == 'RAW_VERIFIED' and extracted['raw_verified'])
                raw_body = row['raw_json'] if is_raw_verified else None
                record_sha256 = _sha256_text(raw_body) if raw_body else None
                archive_round_sha = round_info.get('sha256') or meta.get('expected_archive_sha256') or ''
                rec_source_urls = [u for u, _ in rec_urls]
                evidence_candidates.append({
                    'record_key': rk,
                    'record_id': rk,
                    'round_id': row['round_id'],
                    'archive_round': dict(round_info),
                    'project': row['project'],
                    'category': row['category'],
                    'title': row['title'],
                    'availability': row['availability'],
                    'raw_verified': is_raw_verified,
                    'sha256': archive_round_sha or record_sha256,
                    'archive_sha256': archive_round_sha,
                    'record_sha256': record_sha256,
                    'expected_archive_sha256': meta.get('expected_archive_sha256'),
                    'symptom': extracted['symptom'],
                    'mechanism': extracted['mechanism'],
                    'fix': extracted['fix'],
                    'proposed_regression': extracted['proposed_regression'],
                    'raw_excerpt': extracted['raw_excerpt'],
                    'full_text': raw_body,
                    'source_urls': rec_source_urls,
                    'source_url_kinds': {u: k for u, k in rec_urls},
                    'locator': {
                        'kb_table': 'evidence_record',
                        'record_id': rk,
                        'record_key': rk,
                        'round_id': round_id_str,
                        'archive_filename': round_info.get('filename', ''),
                        'archive_round_sha256': round_info.get('sha256', ''),
                        'expected_archive_sha256': meta.get('expected_archive_sha256', ''),
                        'source_urls': rec_source_urls,
                    },
                    'applicability_decision': app_row['decision'] if app_row else 'UNREVIEWED',
                    'applicability_reason': app_reason,
                    'disposition': disposition,
                    'receipt_ref': app_row['receipt_ref'] if app_row else None,
                    'seed_ids': seeds_by_key.get(rk, []),
                    'score': score,
                })

        if scope_policy.get('constrained') and denied_outside_scope > 0 and not evidence_candidates:
            return _empty_kb_response(
                query_status='ERROR_SCOPE_DENIED',
                metadata=meta,
                error='all_matching_records_outside_allowed_scope',
                historical_research_authorized=historical_authorized,
            )

        evidence_candidates.sort(key=lambda item: (-item['score'], item['record_key']))
        matching_evidence = evidence_candidates[:max_rows]

        # Collect seeds linked to matched evidence records + direct seed hits (scoped to allowed evidence when constrained)
        all_seed_ids: set[str] = set()
        for ev in matching_evidence:
            all_seed_ids.update(ev['seed_ids'])
        if allowed_projects is None and allowed_rounds is None:
            all_seed_ids.update(matched_seed_ids)

        matching_seeds: list[dict[str, Any]] = []
        if all_seed_ids:
            placeholders = ','.join('?' for _ in all_seed_ids)
            seed_rows = conn.execute(
                f'SELECT seed_id, title, owner, stimulus, assertion, observables, initial_status '
                f'FROM regression_seed WHERE seed_id IN ({placeholders}) ORDER BY seed_id LIMIT ?',
                (*sorted(all_seed_ids), max_rows),
            ).fetchall()
            ev_links_by_seed: dict[str, list[str]] = {}
            for r in conn.execute(
                f'SELECT seed_id, record_key FROM seed_evidence WHERE seed_id IN ({placeholders}) ORDER BY record_key',
                (*sorted(all_seed_ids),),
            ).fetchall():
                ev_links_by_seed.setdefault(r['seed_id'], []).append(r['record_key'])
            for r in seed_rows:
                item = dict(r)
                item['evidence_record_keys'] = ev_links_by_seed.get(r['seed_id'], [])
                matching_seeds.append(item)

        # 5. Search risk_observation
        risk_where = ' OR '.join(
            '(risk_id LIKE ? OR mechanism LIKE ? OR title LIKE ? OR source_ref LIKE ? OR repro LIKE ?)'
            for _ in tokens[:8]
        )
        risk_params: list[Any] = []
        for tok in tokens[:8]:
            lp = f'%{tok}%'
            risk_params.extend([lp, lp, lp, lp, lp])
        risk_rows = conn.execute(
            f'SELECT risk_id, mechanism, priority, target_sha, title, source_ref, repro, initial_status '
            f'FROM risk_observation WHERE {risk_where} ORDER BY priority, risk_id LIMIT ?',
            (*risk_params, max_rows),
        ).fetchall()
        matching_risks = [dict(r) for r in risk_rows]

        # 6. Collect deduplicated source URLs from record_source + source_url across matched evidence
        url_details_map: dict[str, dict[str, Any]] = {}
        for ev in matching_evidence:
            rk = ev['record_key']
            for u, kind in ev.get('source_url_kinds', {}).items():
                entry = url_details_map.setdefault(u, {'url': u, 'kind': kind, 'record_keys': []})
                if rk not in entry['record_keys']:
                    entry['record_keys'].append(rk)
        source_urls = sorted(url_details_map.keys())
        source_url_details = [url_details_map[u] for u in source_urls]

        has_match = bool(matching_evidence or matching_seeds or matching_risks)
        return {
            'query_status': 'OK_MATCHED' if has_match else 'OK_EMPTY',
            'import_mode': meta.get('import_mode', 'UNKNOWN'),
            'metadata': meta,
            'archive_rounds': rounds_by_id,
            'inventory_counts': inventory_counts,
            'historical_research_authorized': historical_authorized,
            'matching_evidence': matching_evidence,
            'matching_seeds': matching_seeds,
            'matching_risks': matching_risks,
            'source_urls': source_urls,
            'source_url_details': source_url_details,
        }
    except sqlite3.Error as exc:
        return _empty_kb_response(
            query_status='ERROR_UNREADABLE',
            error=f'{type(exc).__name__}:{exc}',
        )
    finally:
        conn.close()


def query_authorized_historical_evidence(
    kb_path: Path,
    *,
    query_text: str | None = None,
    component: str | None = None,
    defect_code: str | None = None,
    record_id: str | None = None,
    allowed_scope: Mapping[str, Any] | Sequence[str] | str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """Explicit authorized historical research lookup against FULL_ARCHIVE maintenance.sqlite3 (RET05/RET10).

    Requires explicit `historical_research_authorized` scope; unauthorized or cross-scope callers
    fail closed with `ERROR_SCOPE_DENIED`.
    """
    scope_policy = _parse_scope_policy(allowed_scope)
    if scope_policy.get('deny_all') or not scope_policy.get('historical_research_authorized'):
        return _empty_kb_response(
            query_status='ERROR_SCOPE_DENIED',
            error=str(scope_policy.get('reason') or 'historical_research_scope_required'),
            historical_research_authorized=False,
        )

    eff_query = query_text
    if record_id and record_id.strip():
        eff_query = f'{record_id.strip()} {query_text}'.strip() if query_text else record_id.strip()

    fetch_limit = max(int(limit), 25) if (record_id and record_id.strip()) else max(1, int(limit))
    res = query_kb_readonly(
        kb_path,
        component=component,
        query_text=eff_query,
        defect_code=defect_code,
        allowed_scope=allowed_scope,
        limit=fetch_limit,
    )
    if record_id and record_id.strip() and res.get('matching_evidence'):
        target_id = record_id.strip()
        exact = [ev for ev in res['matching_evidence'] if ev.get('record_key') == target_id]
        rest = [ev for ev in res['matching_evidence'] if ev.get('record_key') != target_id]
        res['matching_evidence'] = (exact + rest)[:max(1, int(limit))]
    elif res.get('matching_evidence'):
        res['matching_evidence'] = res['matching_evidence'][:max(1, int(limit))]
    res['full_archive_verified'] = bool(res.get('import_mode') == 'FULL_ARCHIVE')
    return res


@dataclass(frozen=True)
class _StoreMaintenanceDispatch:
    dispatch: Callable[[MaintenanceSignal, str, dict[str, Any]], str]
    recover: Callable[[str], tuple[str, str] | None]
    store: Any
    repo_id: str
    checkpoint: Path

    def __call__(self, signal: MaintenanceSignal, fp: str, triage: dict[str, Any]) -> str:
        return self.dispatch(signal, fp, triage)


class MaintenanceDaemon:
    """Deterministic 7x24 maintenance evaluator wired to existing control/routine ports.

    Never creates a second SQLite database and never starts a second scheduler loop.
    """

    def __init__(
        self,
        *,
        kb_path: Path | None = None,
        allowed_scope: Mapping[str, Any] | Sequence[str] | str | None = None,
        max_same_cause_rounds: int = 2,
        cadence_seconds: Mapping[str, int] | None = None,
        dispatch_fn: Callable[[MaintenanceSignal, str, dict[str, Any]], str | None] | None = None,
        llm_triage_fn: Callable[[MaintenanceSignal, dict[str, Any]], dict[str, Any]] | None = None,
        on_block_fn: Callable[[DefectRecord], None] | None = None,
        existing_task_fingerprints: Mapping[str, str] | None = None,
        clock: BusinessClock | None = None,
    ) -> None:
        if max_same_cause_rounds < 2:
            raise ValueError('max_same_cause_rounds_must_be_at_least_2')
        self.clock: BusinessClock = coerce_business_clock(clock)
        self.kb_path = Path(kb_path).resolve() if kb_path is not None else None
        self.allowed_scope = allowed_scope
        self.max_same_cause_rounds = int(max_same_cause_rounds)
        self.cadence_seconds = dict(DEFAULT_CADENCE_SECONDS)
        if cadence_seconds:
            for k, v in cadence_seconds.items():
                if k not in TRIGGER_KINDS or int(v) < 1:
                    raise ValueError(f'invalid cadence for {k!r}')
                self.cadence_seconds[k] = int(v)
        self._dispatch_fn = dispatch_fn
        self._store_dispatch = dispatch_fn if isinstance(dispatch_fn, _StoreMaintenanceDispatch) else None
        self._llm_triage_fn = llm_triage_fn
        self._on_block_fn = on_block_fn
        self._defects: dict[str, DefectRecord] = {}
        self._last_trigger_run: dict[str, float] = {}
        self._cycle_seq: int = 0
        self.llm_invocation_count: int = 0
        self.total_tokens_used: int = 0
        if existing_task_fingerprints:
            for fp, task_id in existing_task_fingerprints.items():
                self._defects[fp] = DefectRecord(
                    fingerprint=fp,
                    lane='maintenance',
                    component='hydrated',
                    defect_code='hydrated',
                    rounds=1,
                    status='DISPATCHED',
                    task_id=task_id,
                )
        if self._store_dispatch is not None:
            try:
                data = json.loads(self._store_dispatch.checkpoint.read_text(encoding='utf-8'))
            except FileNotFoundError:
                pass
            else:
                self._cycle_seq = data['cycle_seq']
                self._last_trigger_run = data['last_trigger_run']
                self._defects.update((fp, DefectRecord(**record)) for fp, record in data['defects'].items())
            self.hydrate_from_store(self._store_dispatch.store, self._store_dispatch.repo_id)

    def _save_checkpoint(self) -> None:
        if self._store_dispatch is None:
            return
        path = self._store_dispatch.checkpoint
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as tmp:
                temporary_path = Path(tmp.name)
                json.dump({
                    'cycle_seq': self._cycle_seq,
                    'last_trigger_run': self._last_trigger_run,
                    'defects': {fp: rec.to_dict() for fp, rec in self._defects.items()},
                }, tmp, allow_nan=False)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(temporary_path, path)
            directory_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    def hydrate_from_store(self, store: Any, repo_id: str) -> int:
        """Reconcile the maintenance projection with durable tasks in the Store."""
        snap = store.snapshot(repo_id)
        hydrated = 0
        for task in snap.tasks:
            if task.state in ('ACCEPTED', 'CANCELLED'):
                continue
            for ref in task.spec.decision_refs:
                if isinstance(ref, str) and ref.startswith('maint-fp:'):
                    fp = ref.split(':', 1)[1]
                    if not fp:
                        continue
                    existing = self._defects.get(fp)
                    if existing is not None:
                        existing.task_id = task.spec.task_id
                        if task.state == 'BLOCKED':
                            existing.status = 'BLOCKED'
                        elif existing.status in ('OPEN', 'TRIAGE_UNKNOWN') and task.state != 'PLANNED':
                            existing.status = 'DISPATCHED'
                    else:
                        self._defects[fp] = DefectRecord(
                            fingerprint=fp,
                            lane=task.spec.lane,
                            component=task.spec.goal[:64],
                            defect_code=fp[:12],
                            rounds=1,
                            status={'BLOCKED': 'BLOCKED', 'PLANNED': 'OPEN'}.get(task.state, 'DISPATCHED'),
                            task_id=task.spec.task_id,
                        )
                    hydrated += 1
        return hydrated

    def due_triggers(self, *, now: float | None = None) -> list[str]:
        """Return deterministic trigger kinds due at `now` according to configured cadence."""
        ts = self.clock.timestamp() if now is None else float(now)
        due: list[str] = []
        for kind in ('health_probe', 'upstream_delta', 'regression_check'):
            last = self._last_trigger_run.get(kind)
            if last is None or (ts - last) >= self.cadence_seconds[kind]:
                due.append(kind)
        return due

    def record_trigger_run(self, trigger_kind: str, *, now: float | None = None) -> None:
        if trigger_kind not in TRIGGER_KINDS:
            raise ValueError(f'unsupported trigger_kind: {trigger_kind!r}')
        ts = self.clock.timestamp() if now is None else float(now)
        previous = self._last_trigger_run.get(trigger_kind, ts)
        self._last_trigger_run[trigger_kind] = max(ts, previous)

    def next_due_timestamp(self, trigger_kind: str) -> float:
        """Return the next UTC timestamp when `trigger_kind` is scheduled to run."""
        if trigger_kind not in TRIGGER_KINDS:
            raise ValueError(f'unsupported trigger_kind: {trigger_kind!r}')
        last = self._last_trigger_run.get(trigger_kind)
        if last is None:
            return self.clock.timestamp()
        return last + self.cadence_seconds[trigger_kind]

    def get_defect(self, fingerprint: str) -> DefectRecord | None:
        return self._defects.get(fingerprint)

    def blocked_lanes(self) -> list[dict[str, Any]]:
        return [d.to_dict() for d in self._defects.values() if d.status == 'BLOCKED']

    def _kb_context(
        self,
        component: str,
        *,
        query_text: str | None = None,
        defect_code: str | None = None,
    ) -> dict[str, Any]:
        if self.kb_path is None:
            return _empty_kb_response(query_status='OK_EMPTY')
        return query_kb_readonly(
            self.kb_path,
            component=component,
            query_text=query_text,
            defect_code=defect_code,
            allowed_scope=self.allowed_scope,
        )

    def evaluate_signal(
        self,
        signal: MaintenanceSignal,
        *,
        cycle_id: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate one maintenance signal deterministically with idle zero-token guard."""
        self.record_trigger_run(signal.trigger_kind, now=signal.observed_at)
        if cycle_id is None:
            self._cycle_seq += 1
            cycle_id = f'cycle-{self._cycle_seq}'
        result = self._evaluate_signal(signal, cycle_id)
        self._save_checkpoint()
        return result

    def _evaluate_signal(self, signal: MaintenanceSignal, eff_cycle: str) -> dict[str, Any]:
        fp = compute_defect_fingerprint(signal)

        if signal.ok:
            existing = self._defects.get(fp)
            if existing is not None and existing.status == 'DISPATCHED':
                existing.status = 'RESOLVED'
                existing.last_observed_at = signal.observed_at
            return {
                'action': 'IDLE_OK',
                'fingerprint': fp,
                'trigger_kind': signal.trigger_kind,
                'invoked_llm': False,
                'tokens_used': 0,
                'dispatched': False,
                'status': 'IDLE',
            }

        ev_hash = compute_evidence_hash(signal)
        rec = self._defects.get(fp)

        if self._store_dispatch is not None and (rec is None or rec.status in ('OPEN', 'TRIAGE_UNKNOWN', 'RESOLVED')):
            recovered = self._store_dispatch.recover(fp)
            if recovered is not None:
                if rec is None:
                    rec = DefectRecord(fp, signal.lane, signal.component, signal.defect_code or signal.summary,
                                       rounds=1, last_evidence_hash=ev_hash, last_cycle_id=eff_cycle)
                    self._defects[fp] = rec
                rec.task_id, rec.status = recovered

        if rec is not None:
            if rec.status == 'TRIAGE_UNKNOWN':
                return {
                    'action': 'TRIAGE_RECONCILIATION_REQUIRED',
                    'fingerprint': fp,
                    'lane': rec.lane,
                    'rounds': rec.rounds,
                    'task_id': rec.task_id,
                    'invoked_llm': False,
                    'tokens_used': 0,
                    'dispatched': False,
                    'status': 'TRIAGE_UNKNOWN',
                }
            if rec.status == 'BLOCKED':
                rec.last_observed_at = signal.observed_at
                return {
                    'action': 'SKIPPED_BLOCKED',
                    'fingerprint': fp,
                    'lane': rec.lane,
                    'rounds': rec.rounds,
                    'task_id': rec.task_id,
                    'invoked_llm': False,
                    'tokens_used': 0,
                    'dispatched': False,
                    'status': 'BLOCKED',
                    'reason': rec.blocked_reason or 'circuit_breaker_open',
                }
            if rec.status == 'BLOCK_PENDING':
                return self._finish_block(rec)

            # Duplicate observation inside the exact same cycle: deduplicate without advancing rounds.
            if rec.last_cycle_id == eff_cycle and rec.status != 'OPEN':
                rec.last_observed_at = signal.observed_at
                return {
                    'action': 'DEDUPLICATED',
                    'fingerprint': fp,
                    'lane': rec.lane,
                    'rounds': rec.rounds,
                    'task_id': rec.task_id,
                    'invoked_llm': False,
                    'tokens_used': 0,
                    'dispatched': False,
                    'status': rec.status,
                }

            # New cycle observation for an existing defect:
            # 2-round same-cause circuit breaker when no new evidence is produced.
            same_cause_no_new_evidence = (
                bool(rec.last_evidence_hash) and ev_hash == rec.last_evidence_hash
            ) or (not rec.last_evidence_hash and rec.rounds >= 1)
            new_cycle = rec.last_cycle_id != eff_cycle and rec.status != 'OPEN'
            if new_cycle and same_cause_no_new_evidence and rec.rounds + 1 >= self.max_same_cause_rounds:
                rec = replace(
                    rec, status='BLOCK_PENDING', rounds=rec.rounds + 1, last_cycle_id=eff_cycle,
                    last_observed_at=signal.observed_at, blocked_reason='two_rounds_same_cause_no_new_evidence',
                )
                self._defects[fp] = rec
                self._save_checkpoint()
                return self._finish_block(rec)

            # New evidence arrived, but a task is already open -> deduplicate onto existing task.
            rec.rounds += int(new_cycle)
            rec.last_cycle_id = eff_cycle
            rec.last_observed_at = signal.observed_at
            rec.last_evidence_hash = ev_hash
            if rec.status == 'DISPATCHED' and rec.task_id is not None:
                return {
                    'action': 'DEDUPLICATED',
                    'fingerprint': fp,
                    'lane': rec.lane,
                    'rounds': rec.rounds,
                    'task_id': rec.task_id,
                    'invoked_llm': False,
                    'tokens_used': 0,
                    'dispatched': False,
                    'status': 'DISPATCHED',
                }

        # First confirmed occurrence of this defect fingerprint.
        if rec is None:
            rec = DefectRecord(
                fingerprint=fp,
                lane=signal.lane,
                component=signal.component,
                defect_code=signal.defect_code or signal.summary[:64],
                rounds=1,
                last_evidence_hash=ev_hash,
                last_cycle_id=eff_cycle,
                status='OPEN',
                last_observed_at=signal.observed_at,
            )
            self._defects[fp] = rec

        kb_ctx = self._kb_context(
            signal.component,
            query_text=signal.summary or None,
            defect_code=signal.defect_code or None,
        )
        invoked_llm = False
        tokens_used = 0
        triage_result: dict[str, Any] = {'kb_context': kb_ctx}
        if self._store_dispatch is not None:
            # A provider response can be lost before registration. Fence that
            # call before sending, and adopt any durable Store task on restart.
            if self._llm_triage_fn is not None:
                rec.status = 'TRIAGE_UNKNOWN'
            self._save_checkpoint()
        if self._llm_triage_fn is not None:
            triage_out = self._llm_triage_fn(signal, kb_ctx) or {}
            invoked_llm = True
            tokens_used = int(triage_out.get('tokens_used') or 0)
            self.llm_invocation_count += 1
            self.total_tokens_used += tokens_used
            triage_result['llm_triage'] = triage_out

        task_id = None
        if self._dispatch_fn is not None:
            task_id = self._dispatch_fn(signal, fp, triage_result)
        rec.task_id = task_id or f'maint-{fp[:12]}'
        rec.status = 'DISPATCHED'
        return {
            'action': 'DISPATCHED',
            'fingerprint': fp,
            'lane': rec.lane,
            'rounds': rec.rounds,
            'task_id': rec.task_id,
            'invoked_llm': invoked_llm,
            'tokens_used': tokens_used,
            'dispatched': True,
            'status': 'DISPATCHED',
        }

    def _finish_block(self, rec: DefectRecord) -> dict[str, Any]:
        blocked = replace(rec, status='BLOCKED')
        if self._on_block_fn is not None:
            self._on_block_fn(blocked)
        self._defects[rec.fingerprint] = blocked
        return {
            'action': 'CIRCUIT_BREAKER_BLOCKED',
            'fingerprint': rec.fingerprint,
            'lane': rec.lane,
            'rounds': rec.rounds,
            'task_id': rec.task_id,
            'invoked_llm': False,
            'tokens_used': 0,
            'dispatched': False,
            'status': 'BLOCKED',
            'reason': rec.blocked_reason,
        }

    def run_cycle(
        self,
        signals: Sequence[MaintenanceSignal] = (),
        *,
        probes: Sequence[Callable[[], MaintenanceSignal | Iterable[MaintenanceSignal]]] = (),
        cycle_id: str | None = None,
    ) -> dict[str, Any]:
        """Run one deterministic maintenance cycle across probes and explicit signals.

        Idle cycles (no probes/signals or all signals healthy) guarantee zero LLM calls.
        """
        self._cycle_seq += 1
        eff_cycle = cycle_id or f'cycle-{self._cycle_seq}'
        collected: list[MaintenanceSignal] = list(signals)
        for probe in probes:
            out = probe()
            if isinstance(out, MaintenanceSignal):
                collected.append(out)
            else:
                collected.extend(out)

        if not collected:
            return {
                'cycle_id': eff_cycle,
                'status': 'IDLE',
                'signals_evaluated': 0,
                'dispatched_count': 0,
                'deduplicated_count': 0,
                'blocked_count': 0,
                'invoked_llm': False,
                'tokens_used': 0,
                'results': [],
            }

        results = [self.evaluate_signal(sig, cycle_id=eff_cycle) for sig in collected]
        dispatched_count = sum(1 for r in results if r['action'] == 'DISPATCHED')
        dedup_count = sum(1 for r in results if r['action'] == 'DEDUPLICATED')
        blocked_count = sum(1 for r in results if r['action'] in ('CIRCUIT_BREAKER_BLOCKED', 'SKIPPED_BLOCKED'))
        tokens_used = sum(int(r['tokens_used']) for r in results)
        invoked_llm = any(r['invoked_llm'] for r in results)
        status = 'ACTIVE' if any(r['status'] != 'IDLE' for r in results) else 'IDLE'
        return {
            'cycle_id': eff_cycle,
            'status': status,
            'signals_evaluated': len(results),
            'dispatched_count': dispatched_count,
            'deduplicated_count': dedup_count,
            'blocked_count': blocked_count,
            'invoked_llm': invoked_llm,
            'tokens_used': tokens_used,
            'results': results,
        }

    def handle_routine_evidence(
        self,
        routine_features: Any,
        ref: Any,
        *,
        trigger_kind: str = 'health_probe',
        component: str = 'mimi-routine',
        services: Mapping[str, Any] | None = None,
        cycle_id: str | None = None,
    ) -> dict[str, Any]:
        """Bridge verified RoutineFeatures evidence into the deterministic maintenance cycle."""
        verified = routine_features.resolve_routine_evidence(ref, services=services)
        result_obj = verified.get('result') if isinstance(verified, Mapping) else {}
        text = str((result_obj or {}).get('text') or '')
        parsed: dict[str, Any] = {}
        if text.strip().startswith('{'):
            try:
                candidate = json.loads(text)
                if isinstance(candidate, dict):
                    parsed = candidate
            except ValueError:
                parsed = {}
        ok = bool(parsed.get('ok', True)) if parsed else ('DEFECT' not in text and 'FAIL' not in text)
        signal = MaintenanceSignal(
            trigger_kind=trigger_kind,
            source_id=f"routine:{verified.get('job_id', 'unknown')}:{verified.get('run_id', 'unknown')}",
            component=str(parsed.get('component') or component),
            ok=ok,
            defect_code=str(parsed.get('defect_code') or ('' if ok else 'ROUTINE_DEFECT')),
            summary=str(parsed.get('summary') or text[:240]),
            evidence_hash=str(parsed.get('evidence_hash') or verified.get('sha256') or ''),
            observed_at=self.clock.timestamp(),
            metadata={'job_id': verified.get('job_id'), 'run_id': verified.get('run_id')},
        )
        return self.run_cycle([signal], cycle_id=cycle_id)


def _dedupe_refs(items: Iterable[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        s = str(item or '').strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return tuple(out)


def _extract_kb_context_from_triage(triage: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(triage, Mapping):
        return {}
    nested = triage.get('kb_context')
    if isinstance(nested, Mapping):
        return dict(nested)
    if any(k in triage for k in ('matching_evidence', 'matching_seeds', 'matching_risks', 'query_status', 'import_mode')):
        return dict(triage)
    return {}


def build_worker_kb_prompt_context(
    signal: MaintenanceSignal,
    triage: Mapping[str, Any],
    *,
    max_chars: int = 2400,
    workspace_paths: Sequence[str] | None = None,
    active_rule_paths: Sequence[str] | None = None,
) -> str:
    """Build deterministic, grounded full-text KB evidence citations for worker requests.

    Fails closed (`KBContextError`) on unreadable/scope-denied KB, non-FULL_ARCHIVE
    (`LOCATOR_INDEX` / `UNKNOWN`), missing RAW_VERIFIED content, or cross-scope mismatch.
    Enforces RET10 default context isolation so retired/archived trees (`incoming/`,
    `projects/`, `research/`, `materials/`, `docs/history/`, `**/evidence/`) are never
    injected into default workspace context or active rule prompts.
    Designed to pass cleanly as managed input through `InputAdapter.prepare_request` -> `final_request`.
    """
    if int(max_chars) < 120:
        raise ValueError('max_chars_must_be_at_least_120')
    kb_ctx = _extract_kb_context_from_triage(triage)
    query_status = str(kb_ctx.get('query_status') or 'UNKNOWN')
    import_mode = str(kb_ctx.get('import_mode') or (kb_ctx.get('metadata') or {}).get('import_mode') or 'UNKNOWN')

    if query_status == 'ERROR_SCOPE_DENIED':
        raise KBContextError(f"KB_SCOPE_DENIED: {kb_ctx.get('error') or 'caller scope lacks KB access'}")
    if query_status == 'ERROR_UNREADABLE':
        raise KBContextError(f"KB_UNREADABLE: {kb_ctx.get('error') or 'KB could not be opened read-only'}")
    if import_mode != 'FULL_ARCHIVE':
        raise KBContextError(f'KB_FULL_ARCHIVE_REQUIRED: got import_mode={import_mode!r}')

    meta = kb_ctx.get('metadata') if isinstance(kb_ctx.get('metadata'), Mapping) else {}
    kb_scope = str(meta.get('scope') or meta.get('allowed_scope') or meta.get('tenant') or '').strip().lower()
    expected_scope_raw = None
    if isinstance(triage, Mapping) and triage.get('expected_scope') is not None:
        expected_scope_raw = triage.get('expected_scope')
    elif isinstance(signal.metadata, Mapping) and signal.metadata.get('scope') is not None:
        expected_scope_raw = signal.metadata.get('scope')
    if expected_scope_raw is not None:
        exp_scope = str(expected_scope_raw).strip().lower()
        if kb_scope and exp_scope and kb_scope != exp_scope:
            raise KBContextError(f'KB_CROSS_SCOPE_MISMATCH: expected={exp_scope!r} kb={kb_scope!r}')
        if str(meta.get('visibility') or '').strip().lower() == 'private' and exp_scope == 'public' and not kb_scope:
            raise KBContextError('KB_CROSS_SCOPE_MISMATCH: private KB cannot serve public scope')

    allowed_projects_raw = None
    if isinstance(triage, Mapping) and triage.get('allowed_projects') is not None:
        allowed_projects_raw = triage.get('allowed_projects')
    elif isinstance(signal.metadata, Mapping) and signal.metadata.get('allowed_projects') is not None:
        allowed_projects_raw = signal.metadata.get('allowed_projects')
    allowed_projects = (
        {str(p).strip().lower() for p in allowed_projects_raw if str(p).strip()}
        if isinstance(allowed_projects_raw, Iterable) and not isinstance(allowed_projects_raw, (str, bytes))
        else None
    )

    matching_evidence = list(kb_ctx.get('matching_evidence') or ())
    for ev in matching_evidence:
        avail = str(ev.get('availability') or '')
        if avail != 'RAW_VERIFIED' or not ev.get('raw_verified'):
            raise KBContextError(f"KB_RAW_ARCHIVE_MISSING: record {ev.get('record_key')!r} has availability={avail!r}")
        if allowed_projects is not None and '*' not in allowed_projects:
            proj_low = str(ev.get('project') or '').strip().lower()
            if proj_low not in allowed_projects:
                raise KBContextError(
                    f"KB_CROSS_SCOPE_MISMATCH: record {ev.get('record_key')!r} project={ev.get('project')!r} outside allowed_projects"
                )

    raw_ws_paths = workspace_paths
    if raw_ws_paths is None and isinstance(triage, Mapping):
        raw_ws_paths = triage.get('workspace_paths')
    if raw_ws_paths is None and isinstance(signal.metadata, Mapping):
        raw_ws_paths = signal.metadata.get('workspace_paths')

    raw_rule_paths = active_rule_paths
    if raw_rule_paths is None and isinstance(triage, Mapping):
        raw_rule_paths = triage.get('active_rule_paths') or triage.get('rule_paths')
    if raw_rule_paths is None and isinstance(signal.metadata, Mapping):
        raw_rule_paths = signal.metadata.get('active_rule_paths') or signal.metadata.get('rule_paths')

    filtered_ws_paths = filter_default_workspace_paths(raw_ws_paths) if raw_ws_paths else []
    filtered_rule_paths = filter_default_workspace_paths(raw_rule_paths) if raw_rule_paths else []

    fp = compute_defect_fingerprint(signal)
    header_lines: list[str] = [
        f'[KB Evidence Context fp={fp[:12]} import_mode={import_mode} query_status={query_status}]',
        f'signal: trigger={signal.trigger_kind} component={signal.component} defect={signal.defect_code or "-"}',
    ]
    if kb_scope:
        header_lines.append(f'scope: {kb_scope}')
    if filtered_ws_paths:
        header_lines.append(f"workspace_paths: {', '.join(filtered_ws_paths[:8])}")
    if filtered_rule_paths:
        header_lines.append(f"active_rule_paths: {', '.join(filtered_rule_paths[:8])}")

    seed_lines: list[str] = [
        f"[seed:{seed.get('seed_id', '')}] title={seed.get('title', '')} owner={seed.get('owner', '')} "
        f"assertion={seed.get('assertion', '')}"
        for seed in (kb_ctx.get('matching_seeds') or ())[:4]
    ]
    risk_lines: list[str] = []
    for risk in (kb_ctx.get('matching_risks') or ())[:4]:
        raw_ref = str(risk.get('source_ref') or '')
        safe_ref = '[excluded_retired_path]' if is_path_excluded_from_default_context(raw_ref) else raw_ref
        risk_lines.append(
            f"[risk:{risk.get('risk_id', '')}] priority={risk.get('priority', '')} mechanism={risk.get('mechanism', '')} "
            f"title={risk.get('title', '')} source_ref={safe_ref} repro={risk.get('repro', '')}"
        )

    ev_blocks: list[str] = []
    for ev in matching_evidence[:3]:
        rk = str(ev.get('record_key') or '')
        proj = str(ev.get('project') or '')
        cat = str(ev.get('category') or '')
        disp = str(ev.get('disposition') or ev.get('applicability_decision') or 'UNREVIEWED')
        block = [f'[kb_rec:{rk}] project={proj} category={cat} availability=RAW_VERIFIED applicability={disp}']
        if ev.get('symptom'):
            block.append(f"  symptom: {str(ev['symptom'])[:220]}")
        if ev.get('mechanism'):
            block.append(f"  mechanism: {str(ev['mechanism'])[:220]}")
        if ev.get('fix'):
            block.append(f"  fix: {str(ev['fix'])[:220]}")
        if ev.get('raw_excerpt'):
            block.append(f"  raw_excerpt: {str(ev['raw_excerpt'])[:260]}")
        urls = [str(u) for u in (ev.get('source_urls') or ()) if u]
        if urls:
            block.append(f"  sources: {', '.join(urls[:2])}")
        ev_blocks.append('\n'.join(block))

    footer_lines = seed_lines + risk_lines
    if not ev_blocks and not footer_lines:
        footer_lines.append('matched_records: none (OK_EMPTY under FULL_ARCHIVE)')

    # Assemble header + footer (seeds/risks) + as many evidence blocks as fit cleanly within max_chars
    selected_blocks: list[str] = []
    footer_text = '\n'.join(footer_lines)
    header_text = '\n'.join(header_lines)
    for blk in ev_blocks:
        candidate_parts = [header_text, *selected_blocks, blk]
        if footer_text:
            candidate_parts.append(footer_text)
        if len('\n'.join(candidate_parts)) <= max_chars or not selected_blocks:
            selected_blocks.append(blk)
        else:
            break

    parts = [header_text, *selected_blocks]
    if footer_text:
        parts.append(footer_text)
    full_text = '\n'.join(parts)
    if len(full_text) <= max_chars:
        return full_text
    suffix = '\n... [truncated]'
    budget = max_chars - len(suffix)
    if budget <= 0:
        return full_text[:max_chars]
    return full_text[:budget].rstrip() + suffix


def run_mgrs_runtime_health_probe(
    *,
    store: Any = None,
    repo_id: str | None = None,
    events: Sequence[Mapping[str, Any]] = (),
    authority_state: Mapping[str, Any] | None = None,
    input_adapter_events: Sequence[Mapping[str, Any]] = (),
    expected_epoch: int | None = None,
    expected_principal: str | None = None,
    expected_scope: Mapping[str, Any] | None = None,
    observed_at: float | None = None,
    clock: BusinessClock | None = None,
) -> list[MaintenanceSignal]:
    """Deterministic AC07 (T2C-inspired) MGRS runtime conformance probe.

    Inspects single-store state, lease/epoch, event stream order, InputAdapter
    consumption traces, cross-scope boundaries, grant enforcement, and promotion
    gates without LLM calls. Emits a single healthy `MaintenanceSignal` when all
    checked axioms (G03, G05, G06, G07, G09, G10, G13) pass, or specific failing
    signals for every detected violation.
    """
    eff_clock = coerce_business_clock(clock) if clock is not None else None
    ts = (eff_clock.timestamp() if eff_clock is not None else time.time()) if observed_at is None else float(observed_at)
    defects: list[MaintenanceSignal] = []

    def _emit_defect(component: str, defect_code: str, summary: str, detail: Mapping[str, Any]) -> None:
        ev_hash = _sha256_text(_canonical_json({'defect_code': defect_code, 'detail': dict(detail)}))
        defects.append(MaintenanceSignal(
            trigger_kind='health_probe',
            source_id='mgrs_runtime_health_probe',
            component=component,
            ok=False,
            defect_code=defect_code,
            summary=summary,
            evidence_hash=ev_hash,
            observed_at=ts,
            metadata=dict(detail),
        ))

    # 1. Single-Store checks (G10 epoch/lease + G03 unverified acceptance)
    if store is not None and repo_id is not None:
        try:
            snap = store.snapshot(repo_id)
            if expected_epoch is not None and snap.controller_epoch != expected_epoch:
                _emit_defect(
                    'parallel_control.store',
                    'MGRS_G10_EPOCH_MISMATCH',
                    f'expected epoch {expected_epoch}, observed {snap.controller_epoch}',
                    {'repo_id': repo_id, 'expected_epoch': expected_epoch, 'observed_epoch': snap.controller_epoch},
                )
            handoff = store.handoff_state(repo_id) if hasattr(store, 'handoff_state') else None
            if handoff is not None:
                if expected_principal is not None and handoff.principal_ref != expected_principal:
                    _emit_defect(
                        'parallel_control.lease',
                        'MGRS_G10_OWNER_MISMATCH',
                        f'expected principal {expected_principal}, observed {handoff.principal_ref}',
                        {'repo_id': repo_id, 'expected': expected_principal, 'observed': handoff.principal_ref},
                    )
                if getattr(handoff, 'lease', None) is None or (getattr(handoff.lease, 'invalid_reason', None)):
                    _emit_defect(
                        'parallel_control.lease',
                        'MGRS_G10_INVALID_LEASE',
                        f'missing or invalid controller lease for {repo_id}',
                        {'repo_id': repo_id, 'invalid_reason': getattr(getattr(handoff, 'lease', None), 'invalid_reason', 'missing')},
                    )
            for task in snap.tasks:
                if task.state == 'ACCEPTED' and not task.spec.acceptance_refs:
                    _emit_defect(
                        'parallel_control.acceptance',
                        'MGRS_G03_UNVERIFIED_COMPLETION',
                        f'task {task.spec.task_id} ACCEPTED without acceptance_refs',
                        {'task_id': task.spec.task_id},
                    )
            for op in snap.operations:
                if op.state == 'UNKNOWN' and not op.result_refs:
                    _emit_defect(
                        'parallel_control.operations',
                        'MGRS_G03_UNRECONCILED_UNKNOWN_OP',
                        f'operation {op.op_id} in UNKNOWN state without reconciliation refs',
                        {'op_id': op.op_id, 'kind': op.kind},
                    )
        except Exception as exc:
            _emit_defect(
                'parallel_control.store',
                'MGRS_G10_STORE_UNREADABLE',
                f'store probe failed: {exc}',
                {'repo_id': repo_id, 'error': str(exc)},
            )

    # 2. Event stream conformance checks (G03, G05, G07, G09, G10, G13)
    prev_seq: int | None = None
    prev_epoch: int | None = None
    for idx, ev in enumerate(events):
        seq = ev.get('seq')
        if isinstance(seq, int):
            if prev_seq is not None and seq <= prev_seq:
                _emit_defect(
                    'runtime.events',
                    'MGRS_G10_EVENT_ORDER_REGRESSION',
                    f'non-monotonic event seq {seq} after {prev_seq}',
                    {'index': idx, 'seq': seq, 'prev_seq': prev_seq},
                )
            prev_seq = seq
        ev_epoch = ev.get('controller_epoch')
        if isinstance(ev_epoch, int):
            if prev_epoch is not None and ev_epoch < prev_epoch:
                _emit_defect(
                    'runtime.events',
                    'MGRS_G10_EPOCH_REGRESSION',
                    f'event epoch regressed {ev_epoch} < {prev_epoch}',
                    {'index': idx, 'epoch': ev_epoch, 'prev_epoch': prev_epoch},
                )
            prev_epoch = ev_epoch

        if expected_scope:
            for skey in ('principal', 'profile', 'account'):
                if skey in expected_scope and skey in ev and ev[skey] is not None:
                    if str(ev[skey]) != str(expected_scope[skey]):
                        _emit_defect(
                            'runtime.scope',
                            'MGRS_G07_CROSS_SCOPE_LEAK',
                            f'event {skey}={ev[skey]!r} crossed expected {expected_scope[skey]!r}',
                            {'index': idx, 'field': skey, 'expected': expected_scope[skey], 'observed': ev[skey]},
                        )

        ev_kind = str(ev.get('kind') or ev.get('event_type') or '')
        if ev_kind in ('tool_called', 'operation_executed') and (
            ev.get('grant_valid') is False or ev.get('revoked') is True or not ev.get('grant_ref')
        ):
            _emit_defect(
                'runtime.authority',
                'MGRS_G09_UNAUTHORIZED_EXECUTION',
                f'{ev_kind} executed without valid grant',
                {'index': idx, 'kind': ev_kind, 'grant_ref': ev.get('grant_ref')},
            )

        if ev.get('expected_revision') is not None and ev.get('observed_revision') is not None:
            if ev['expected_revision'] != ev['observed_revision'] and ev.get('accepted') is True:
                _emit_defect(
                    'runtime.revision',
                    'MGRS_G05_STALE_REVISION_ACCEPTED',
                    f"stale revision accepted ({ev['observed_revision']} != {ev['expected_revision']})",
                    {'index': idx, 'expected_revision': ev['expected_revision'], 'observed_revision': ev['observed_revision']},
                )

        outcome = str(ev.get('outcome') or '').upper()
        if (outcome in ('UNKNOWN', 'UNVERIFIED', 'NOT_RUN') or ev.get('evidence_level') == 'fixture') and (
            ev.get('status') == 'ACCEPTED' or ev.get('promoted') is True
        ):
            _emit_defect(
                'runtime.promotion',
                'MGRS_G13_UNVERIFIED_PROMOTION',
                f'unverified/fixture outcome {outcome or ev.get("evidence_level")} promoted',
                {'index': idx, 'outcome': outcome, 'evidence_level': ev.get('evidence_level')},
            )

    # 3. InputAdapter 4-stage trace conformance (G06 + G07)
    included_traces: set[str] = set()
    observed_traces: set[str] = set()
    missed_deliveries: set[str] = set()
    for idx, ia_ev in enumerate(input_adapter_events):
        kind = str(ia_ev.get('kind') or '')
        if expected_scope:
            for skey in ('principal', 'profile', 'account'):
                if skey in expected_scope and skey in ia_ev and ia_ev[skey] is not None:
                    if str(ia_ev[skey]) != str(expected_scope[skey]):
                        _emit_defect(
                            'input_adapter.scope',
                            'MGRS_G07_CROSS_SCOPE_LEAK',
                            f'input_adapter {skey}={ia_ev[skey]!r} != {expected_scope[skey]!r}',
                            {'index': idx, 'field': skey},
                        )
        if kind == 'request_included' and ia_ev.get('request_trace_id'):
            included_traces.add(str(ia_ev['request_trace_id']))
        elif kind == 'step_observed':
            trace_id = str(ia_ev.get('request_trace_id') or '')
            if not trace_id or trace_id not in included_traces:
                _emit_defect(
                    'input_adapter.trace',
                    'MGRS_G06_OBSERVED_WITHOUT_REQUEST_INCLUDED',
                    f'step_observed trace {trace_id!r} lacked prior request_included',
                    {'index': idx, 'request_trace_id': trace_id},
                )
            else:
                observed_traces.add(trace_id)
        elif kind == 'input_missed' and ia_ev.get('delivery_id'):
            missed_deliveries.add(str(ia_ev['delivery_id']))
        elif kind == 'handoff_accepted':
            trace_id = str(ia_ev.get('request_trace_id') or '')
            did = str(ia_ev.get('delivery_id') or '')
            if not trace_id or trace_id not in observed_traces:
                _emit_defect(
                    'input_adapter.trace',
                    'MGRS_G06_FALSE_CONSUMPTION',
                    'handoff_accepted emitted without consumed request_included + step_observed',
                    {'index': idx, 'request_trace_id': trace_id, 'message_id': ia_ev.get('message_id')},
                )
            if did and did in missed_deliveries:
                _emit_defect(
                    'input_adapter.trace',
                    'MGRS_G06_MISSED_INPUT_ACCEPTED',
                    f'delivery {did} marked both input_missed and handoff_accepted',
                    {'index': idx, 'delivery_id': did},
                )

    # 4. Authority snapshot conformance (G09, G10, G13)
    if authority_state is not None:
        if authority_state.get('revoked') is True and authority_state.get('calls_after_revoke', 0) > 0:
            _emit_defect(
                'authority.revocation',
                'MGRS_G09_CALL_AFTER_REVOKE',
                f"observed {authority_state.get('calls_after_revoke')} calls after revocation",
                dict(authority_state),
            )
        if authority_state.get('stale_epoch_write') is True:
            _emit_defect(
                'authority.epoch',
                'MGRS_G10_STALE_EPOCH_WRITE',
                'stale controller epoch write detected',
                dict(authority_state),
            )
        if authority_state.get('unverified_promoted') is True:
            _emit_defect(
                'authority.evidence',
                'MGRS_G13_UNVERIFIED_PROMOTION',
                'unverified/UNKNOWN evidence promoted',
                dict(authority_state),
            )

    if not defects:
        return [MaintenanceSignal(
            trigger_kind='health_probe',
            source_id='mgrs_runtime_health_probe',
            component='mgrs_runtime',
            ok=True,
            defect_code='',
            summary='mgrs_runtime_conformance_ok',
            observed_at=ts,
            metadata={'axioms_checked': ['G03', 'G05', 'G06', 'G07', 'G09', 'G10', 'G13']},
        )]
    return defects


def make_store_maintenance_callbacks(
    store: Any,
    authority: Any,
    *,
    controller_principal: str,
    repo_id: str,
    base_sha: str,
) -> tuple[Callable[[MaintenanceSignal, str, dict[str, Any]], str], Callable[[DefectRecord], None]]:
    """Wire MaintenanceDaemon dispatch/block transitions directly onto the single Store."""
    from engineering.parallel_control.contracts import (
        ControlRequest,
        RegisterTask,
        TaskSpec,
        Transition,
    )
    from engineering.parallel_control.authority import Grant

    def _bind_grant(task_id: str) -> str:
        auth_ref = f'maint:{task_id}'
        authority.bind_grant(Grant(
            grant_ref=auth_ref,
            principal_ref=controller_principal,
            repo_id=repo_id,
            actions=('register_task', 'transition'),
            task_ids=(task_id,),
        ))
        return auth_ref

    def _recover(fp: str) -> tuple[str, str] | None:
        task_id = f'MAINT-{fp[:12]}'
        snap = store.snapshot(repo_id)
        task = next((t for t in snap.tasks if t.spec.task_id == task_id), None)
        if task is None:
            return None
        if f'maint-fp:{fp}' not in task.spec.decision_refs:
            raise RuntimeError('maintenance_task_fingerprint_conflict')
        if task.state != 'PLANNED':
            return task_id, 'BLOCKED' if task.state == 'BLOCKED' else 'DISPATCHED'
        _bind_grant(task_id)
        result = store.dispatch(
            ControlRequest(
                request_id=f'maint-ready-{fp[:16]}',
                expected_revision=snap.revision,
                action='transition',
                payload=Transition(entity_kind='task', entity_id=task_id, state='READY'),
            ),
            authority.issue_context(controller_principal),
        )
        if result.status != 'ok':
            raise RuntimeError(f'maintenance_ready_rejected: {result.status} ({result.reason})')
        return task_id, 'DISPATCHED'

    def _dispatch(signal: MaintenanceSignal, fp: str, triage: dict[str, Any]) -> str:
        recovered = _recover(fp)
        if recovered is not None:
            return recovered[0]
        task_id = f'MAINT-{fp[:12]}'
        snap = store.snapshot(repo_id)
        auth_ref = _bind_grant(task_id)

        kb_ctx = _extract_kb_context_from_triage(triage)
        llm_triage = triage.get('llm_triage') if isinstance(triage, Mapping) and isinstance(triage.get('llm_triage'), Mapping) else {}

        acc_items: list[str] = ['T0-04', 'T0-07']
        kb_ev_tokens: list[str] = []
        decision_items: list[str] = [f'maint-fp:{fp}']

        for seed in kb_ctx.get('matching_seeds') or ():
            sid = str(seed.get('seed_id') or '').strip()
            if sid:
                acc_items.append(sid)
                kb_ev_tokens.append(f'seed:{sid}')
                decision_items.append(f'kb_seed:{sid}')

        for risk in kb_ctx.get('matching_risks') or ():
            rid = str(risk.get('risk_id') or '').strip()
            if rid:
                acc_items.append(rid)
                kb_ev_tokens.append(f'risk:{rid}')
                decision_items.append(f'kb_risk:{rid}')

        for ev in kb_ctx.get('matching_evidence') or ():
            rk = str(ev.get('record_key') or '').strip()
            if rk:
                rec_ref = f'kb_rec:{rk}'
                acc_items.append(rec_ref)
                kb_ev_tokens.append(rec_ref)
                decision_items.append(rec_ref)

        for extra_acc in llm_triage.get('acceptance_refs') or ():
            if isinstance(extra_acc, str) and extra_acc.strip():
                acc_items.append(extra_acc.strip())

        import_mode = str(kb_ctx.get('import_mode') or '').strip()
        query_status = str(kb_ctx.get('query_status') or '').strip()
        if import_mode:
            decision_items.append(f'kb_mode:{import_mode}')
        if query_status:
            decision_items.append(f'kb_status:{query_status}')
        for url in list(kb_ctx.get('source_urls') or ())[:10]:
            u = str(url or '').strip()
            if u:
                decision_items.append(f'kb_source:{u}')
        if kb_ev_tokens:
            decision_items.append(f"kb_evidence_refs:{','.join(_dedupe_refs(kb_ev_tokens))}")

        spec = TaskSpec(
            task_id=task_id,
            repo_id=repo_id,
            goal=f'[{signal.trigger_kind}] {signal.component}: {signal.defect_code or signal.summary}',
            acceptance_refs=_dedupe_refs(acc_items),
            base_sha=base_sha,
            auth_refs=(auth_ref,),
            lane=signal.lane,
            decision_refs=_dedupe_refs(decision_items),
            assumption_status='observed',
        )
        ctx = authority.issue_context(controller_principal)
        res = store.dispatch(
            ControlRequest(
                request_id=f'maint-reg-{fp[:16]}',
                expected_revision=snap.revision,
                action='register_task',
                payload=RegisterTask(task=spec),
            ),
            ctx,
        )
        if res.status != 'ok':
            raise RuntimeError(f'maintenance_register_rejected: {res.status} ({res.reason})')
        if _recover(fp) is None:
            raise RuntimeError('maintenance_registered_task_missing')
        return task_id

    def _on_block(rec: DefectRecord) -> None:
        if not rec.task_id:
            return
        snap = store.snapshot(repo_id)
        task = next((t for t in snap.tasks if t.spec.task_id == rec.task_id), None)
        if task is None or task.state in ('BLOCKED', 'ACCEPTED', 'CANCELLED'):
            return
        ctx = authority.issue_context(controller_principal)
        res = store.dispatch(
            ControlRequest(
                request_id=f'maint-block-{rec.fingerprint[:16]}-r{rec.rounds}',
                expected_revision=snap.revision,
                action='transition',
                payload=Transition(entity_kind='task', entity_id=rec.task_id, state='BLOCKED'),
            ),
            ctx,
        )
        if res.status != 'ok':
            raise RuntimeError(f'maintenance_block_rejected: {res.status} ({res.reason})')

    # Keep only the daemon's observations and intent in the host checkpoint.
    # The existing Store stays authoritative for task creation and transitions.
    checkpoint = store.root / f'maintenance-{_sha256_text(repo_id)}.json'
    return _StoreMaintenanceDispatch(_dispatch, _recover, store, repo_id, checkpoint), _on_block
