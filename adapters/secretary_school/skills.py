"""Untrusted skill drafts and injectable P2/P5 ports. No model or database I/O."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, Optional
import copy
import hashlib
import json
import re

STATES = ('draft', 'tested', 'awaiting_approval', 'approved', 'published',
          'returned_for_revision', 'revoked', 'needs_review')
SCENARIOS = {'positive': 'trigger', 'negative': 'skip', 'missing_capability': 'stop'}


def digest(value):
    return 'sha256:' + hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                                separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', value):
        raise ValueError('invalid identifier')
    return value


@dataclass(frozen=True)
class ExecutionRequest:
    execution_id: str
    workflow_id: str
    task_kind: str
    policy_role: str
    input_payload: dict
    source_refs: tuple
    output_schema: dict
    budget: dict


@dataclass(frozen=True)
class ExecutionResult:
    execution_id: str
    status: str  # ok / partial / unknown / failed; P2 integration translates its statuses
    payload: Optional[dict] = None
    evidence: tuple = ()
    usage_refs: Optional[tuple] = None  # unavailable is not zero usage
    unknowns: tuple = ()

    def __post_init__(self):
        if self.status not in ('ok', 'partial', 'unknown', 'failed'):
            raise ValueError('unsupported execution status')


class ExecutionPort(Protocol):
    def execute(self, request: ExecutionRequest) -> ExecutionResult: ...


class ReadingRecordsPort(Protocol):
    def read(self, record_ids: tuple) -> dict:
        """Return trusted records {id: {source_id, revision, active, verified}}."""
        ...


class ScenarioPort(Protocol):
    def run(self, candidate: dict, scenario: str) -> dict:
        """Trusted harness returns observed behavior and evidence, never model assessment."""
        ...


@dataclass
class FakeExecution:
    result: ExecutionResult
    requests: list = field(default_factory=list)

    def execute(self, request):
        self.requests.append(request)
        return self.result


@dataclass
class FakeReadingRecords:
    records: dict

    def read(self, record_ids):
        return copy.deepcopy({k: self.records[k] for k in record_ids if k in self.records})


def candidate(document, version=1):
    """Strict allowlist prevents model-provided approvals, paths or state from entering a draft."""
    required = {'skill_id', 'trigger', 'inputs', 'procedure', 'required_tools', 'outputs',
                'stop_rules', 'provenance', 'applicability', 'counterexample'}
    if not isinstance(document, dict) or set(document) != required:
        raise ValueError('candidate fields mismatch')
    identifier(document['skill_id'])
    if type(version) is not int or version < 1:
        raise ValueError('invalid version')
    for key in required - {'skill_id', 'provenance', 'required_tools'}:
        if not isinstance(document[key], str) or not document[key].strip():
            raise ValueError('missing ' + key)
    for key in ('provenance', 'required_tools'):
        if not isinstance(document[key], list) or any(not isinstance(x, str) or not x for x in document[key]):
            raise ValueError('invalid ' + key)
        if len(set(document[key])) != len(document[key]):
            raise ValueError('duplicate ' + key)
    result = {'document': copy.deepcopy(document), 'version': version, 'state': 'draft'}
    result['content_hash'] = digest({'document': result['document'], 'version': version})
    return result


def revise(previous, document):
    return candidate(document, previous['version'] + 1)


def validate(draft, records, tools, harness):
    draft = candidate(draft['document'], draft['version'])
    doc = draft['document']
    refs = doc['provenance']
    verified = records.read(tuple(refs))
    if not refs or any(not verified.get(r, {}).get('active') or
                       not verified.get(r, {}).get('verified') or
                       not verified[r].get('source_id') or not verified[r].get('revision') for r in refs):
        return dict(draft, state='returned_for_revision', reason='unverified_source')
    missing = sorted(set(doc['required_tools']) - set(tools))
    if missing:
        return dict(draft, state='returned_for_revision', capability='blocked_by_capability', missing_tools=missing)
    results = {kind: harness.run(copy.deepcopy(draft), kind) for kind in SCENARIOS}
    passed = all(isinstance(r, dict) and r.get('observed') == SCENARIOS[kind]
                 and r.get('evidence') and r.get('status') == 'ok' for kind, r in results.items())
    return dict(draft, state='tested' if passed else 'returned_for_revision',
                validation={'content_hash': draft['content_hash'], 'scenarios': results},
                sources=verified)


def draft_skill(request, runner):
    if request.task_kind != 'skill_draft':
        raise ValueError('only skill_draft is allowed')
    result = runner.execute(request)
    if result.execution_id != request.execution_id:
        raise ValueError('execution mismatch')
    # partial/unknown never become publishable candidates; evidence stays unverified here.
    return (candidate(result.payload) if result.status == 'ok' else None), result
