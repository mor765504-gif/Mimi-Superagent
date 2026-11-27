"""Native Hermes provider: scoped snapshots and explicit Core context tools only."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import fcntl
import json
import os
import tempfile
from pathlib import Path
from typing import Callable, Sequence

from agent.memory_provider import MemoryProvider
from adapters.capability_contracts import MemoryProjection, strip_model_supplied_bindings
from .core_port import CoreContextPort, memory_payload_digest, read_binding, socket_port_factory, validate_socket_binding
from .projection import (
    EXPRESSION_CLASS,
    EXPRESSION_SUBJECT_PREFIX,
    extract_compaction_anchors,
    format_compaction_context,
    is_expression_row,
    is_native_source_ref,
    normalize_expression_entry,
    parse_expression_row,
    rank_facts,
    select_expressions,
    select_prompt,
)


class MimiMemoryProvider(MemoryProvider):
    def __init__(self, port_factory: Callable[[dict, str], CoreContextPort] | None = None):
        self._factory = socket_port_factory if port_factory is None else port_factory
        self._binding = None
        # Multiplexed Hermes uses a context-local home, not process environment.
        from hermes_constants import get_hermes_home
        self._home = str(get_hermes_home())
        self._reason = 'not_initialized'
        self._ready = False
        self._ports = {}
        self._known = {}
        self._requests = {}
        self._prompt = ''
        self._query = ''
        self._selection_report = {}
        self._session_id = ''
        self._init_kwargs = {}
        self._primary = False
        self._author_allowed = True
        self._write_readback_unknown = False

    @property
    def name(self) -> str:
        return 'mimi_memory'

    def is_available(self) -> bool:
        try:
            self._binding = read_binding(self._home)
            if self._factory is socket_port_factory:
                validate_socket_binding(self._binding)
        except (ValueError, OSError) as exc:
            self._reason = str(exc) if isinstance(exc, ValueError) else 'binding_invalid'
            return False
        self._reason = ''
        return True

    def unavailable_reason(self) -> str:
        return self._reason

    def initialize(self, session_id: str, **kwargs) -> None:
        self._ready = False
        self._prompt = ''
        self._query = ''
        self._selection_report = {}
        self._ports = {}
        self._known = {}
        self._requests = {}
        self._write_readback_unknown = False
        self._session_id = session_id
        self._init_kwargs = dict(kwargs)
        self._author_allowed = True
        if not self.is_available():
            return
        try:
            home = Path(kwargs.get('hermes_home', ''))
            if not home.is_absolute() or home.is_symlink() or home.resolve() != Path(self._binding['home']).resolve():
                raise ValueError('binding_home_mismatch')
            if kwargs.get('user_id') is not None and kwargs['user_id'] != self._binding['owner_user_id']:
                raise ValueError('binding_user_mismatch')
            if kwargs.get('agent_identity') is not None and kwargs['agent_identity'] != self._binding['profile']:
                raise ValueError('binding_profile_mismatch')
            self._primary = kwargs.get('agent_context', 'primary') == 'primary'
            for scope in self._binding['read_scopes']:
                self._known[scope] = self._snapshot(scope)
            self._rebuild_prompt()
            self._reason = ''
            self._ready = True
        except Exception:
            self._ports = {}
            self._known = {}
            self._reason = 'binding_or_port_unavailable'

    def _port(self, scope: str) -> CoreContextPort:
        if scope not in self._binding['read_scopes'] + self._binding['write_scopes']:
            raise ValueError('scope_denied')
        if scope not in self._ports:
            self._ports[scope] = self._factory(deepcopy(self._binding), scope)
        return self._ports[scope]

    def _snapshot(self, scope: str) -> dict:
        snapshot = self._port(scope).get_memory_snapshot()
        if (not isinstance(snapshot, dict) or snapshot.get('owner_ref') != self._binding['owner_ref']
                or snapshot.get('scope') != scope):
            raise ValueError('port_binding_mismatch')
        revision = snapshot.get('scope_revision')
        if not isinstance(revision, str) or not revision.isascii() or not revision.isdecimal():
            raise ValueError('port_revision_mismatch')
        if not isinstance(snapshot.get('facts'), list) or not isinstance(snapshot.get('tombstones'), list):
            raise ValueError('port_snapshot_mismatch')
        subjects = set()
        for row in snapshot['facts'] + snapshot['tombstones']:
            if (not isinstance(row, dict) or type(row.get('version')) is not int or row['version'] < 1
                    or not isinstance(row.get('subject_key'), str) or not row['subject_key'].strip()
                    or row['subject_key'] in subjects):
                raise ValueError('port_subject_or_version_mismatch')
            subjects.add(row['subject_key'])
        for row in snapshot['facts']:
            if (row.get('owner_ref') != self._binding['owner_ref'] or row.get('scope') != scope
                    or row.get('lifecycle') not in ('active', 'stable', 'temporary')
                    or not isinstance(row.get('summary'), str)):
                raise ValueError('port_fact_mismatch')
            if (row.get('importance', 'medium') not in ('high', 'medium', 'low')
                    or any(row.get(key) is not None and not isinstance(row[key], str)
                           for key in ('source', 'source_ref', 'domain'))):
                raise ValueError('port_fact_metadata_mismatch')
        for row in snapshot['tombstones']:
            if set(row) != {'subject_key', 'version', 'updated_at'} or not isinstance(row['updated_at'], str):
                raise ValueError('port_tombstone_mismatch')
        json.dumps(snapshot, allow_nan=False)
        return deepcopy(snapshot)

    @staticmethod
    def _revision(snapshot: dict) -> str:
        return snapshot['scope_revision']

    @staticmethod
    def _subject(snapshot: dict, subject: str) -> dict | None:
        return next((r for r in snapshot.get('facts', []) + snapshot.get('tombstones', [])
                     if r['subject_key'] == subject), None)

    def _projection(self, scope: str, snapshot: dict) -> MemoryProjection:
        # The host-bound snapshot determines current validity, including expiry.
        # Persona expression entries never masquerade as factual user/business memories.
        fact_rows = [(scope, row) for row in snapshot['facts'] if not is_expression_row(row)]
        active = [row for _, row, _ in rank_facts(fact_rows, self._query)]
        validity = ('corrected' if any(r['version'] > 1 for r in active) else 'active') if active else (
            'withdrawn' if snapshot['tombstones'] else 'unknown')
        projection = MemoryProjection(owner_ref=self._binding['owner_ref'], scope=scope,
                                      revision=self._revision(snapshot), facts=tuple(active),
                                      source_refs=tuple(r['source_ref'] for r in active if r.get('source_ref')),
                                      validity=validity)
        projection.validate()
        return projection

    def _scope_readable(self, scope: str) -> bool:
        if not self._binding or scope not in self._binding['read_scopes']:
            return False
        return bool(getattr(self._port(scope), 'can_read', True))

    def _rebuild_prompt(self) -> None:
        # Selection shares one budget across scopes; all inputs were freshly
        # validated by _snapshot. No selection cache can authorize a memory read.
        for scope in self._binding['read_scopes']:
            self._projection(scope, self._known[scope])  # Preserve capability/v1 validation.
        self._prompt, self._selection_report = select_prompt(self._binding, self._known, self._query)

    def _refresh_scope(self, scope: str) -> None:
        # Refresh the written scope and any missing sibling read scopes so a
        # healthy write after a transient read failure recovers cleanly without
        # triggering KeyError in _rebuild_prompt().
        refreshed = {} if self._write_readback_unknown else dict(self._known)
        if self._scope_readable(scope):
            refreshed[scope] = self._snapshot(scope)
        for read_scope in self._binding['read_scopes']:
            if read_scope not in refreshed:
                refreshed[read_scope] = self._snapshot(read_scope)
        self._known = refreshed
        self._rebuild_prompt()
        self._reason = ''
        self._write_readback_unknown = False

    def _refresh_prompt(self) -> bool:
        # Publish only a complete validated read set. Never fall back to a stale
        # prompt when one scope is unavailable or its binding is uncertain.
        self._prompt = ''
        self._selection_report = {}
        self._known = {}
        if not self._ready:
            return False
        try:
            snapshots = {scope: self._snapshot(scope) for scope in self._binding['read_scopes']}
            self._known = snapshots
            self._rebuild_prompt()
            self._reason = ''
            return True
        except Exception:
            self._known = {}
            self._prompt = ''
            self._reason = 'current_snapshot_unavailable'
            return False

    def system_prompt_block(self) -> str:
        # Passive request assembly must not release an unknown write-readback.
        # Explicit recall or the next turn's complete refresh reconciles it.
        if not self._ready or self._write_readback_unknown:
            return ''
        self._refresh_prompt()
        return self._prompt

    def selection_report(self) -> dict:
        """Current scoped selection metadata, never a stale diagnostic cache.

        This accessor has the same readback quarantine and complete-read-set
        requirements as the prompt. It does not disclose summaries or queries.
        """
        if not self.system_prompt_block():
            return dict(status='unavailable', partial=True, selected=[], omitted=[],
                        reason='write_readback_unknown' if self._write_readback_unknown else self._reason)
        return deepcopy(self._selection_report)

    def get_tool_schemas(self) -> list[dict]:
        binding = self._binding or {}
        schemas = []
        for action, scopes in (('recall', binding.get('read_scopes', [])),
                               ('remember', binding.get('write_scopes', [])),
                               ('forget', binding.get('write_scopes', []))):
            properties = {'scope': {'type': 'string', 'enum': list(scopes)}}
            required = ['scope']
            if action == 'recall':
                properties['evidence_subject'] = {'type': 'string', 'minLength': 1, 'description':
                    'Read the original user excerpt for one current subject_key if the host can verify it.'}
            if action != 'recall':
                properties['subject_key'] = {'type': 'string', 'minLength': 1}
                properties['expected_revision'] = {'type': 'string', 'description':
                    'Revision returned by recall or a write; required for corrections and withdrawal.'}
                required.append('subject_key')
            if action == 'remember':
                properties['summary'] = {'type': 'string', 'minLength': 1, 'maxLength': 500}
                properties['source_quote'] = {'type': 'string', 'minLength': 1, 'maxLength': 500, 'description':
                    'Optional verbatim supporting words from the current user message when the summary is a paraphrase.'}
                required.append('summary')
            if action == 'forget':
                required.append('expected_revision')
            schemas.append({'name': 'mimi_memory_' + action,
                            'description': {'recall': 'Read explicitly permitted Core memory in this scope.',
                                'remember': 'Store an explicitly requested stable fact, preference or correction. '
                                            'Do not store conversation transcripts or learning-library material.',
                                'forget': 'Withdraw a memory as a permanent tombstone; cannot be restored by remember.'}[action],
                            'parameters': {'type': 'object', 'properties': properties,
                                           'required': required, 'additionalProperties': False}})
        return schemas

    @staticmethod
    def _error(reason: str, **extra) -> dict:
        return dict(applied=False, reason=reason, **extra)

    def _evidence_binding(self, scope: str, summary: str) -> dict:
        return dict(owner_ref=self._binding['owner_ref'], profile=self._binding['profile'],
                    scope=scope, summary=summary)

    def _recall_evidence(self, scope: str, subject: str, authority) -> dict:
        if not isinstance(subject, str) or not subject.strip():
            return self._error('invalid_args')
        subject = subject.strip().lower()
        result = dict(scope=scope, subject_key=subject, evidence={'status': 'unavailable'})
        fact = self._subject(self._known[scope], subject)
        if not fact or not is_native_source_ref(fact.get('source_ref')) or authority is None or not self._author_allowed:
            return result
        try:
            proof = authority.resolve(source_ref=fact['source_ref'], **self._evidence_binding(scope, fact['summary']))
        except Exception:
            return result
        if (not isinstance(proof, dict) or proof.get('role') != 'user'
                or proof.get('verification') != 'excerpt_matched'
                or not isinstance(proof.get('excerpt'), str) or not 0 < len(proof['excerpt']) <= 700
                or not isinstance(proof.get('matched_quote'), str) or not proof['matched_quote'].strip()
                or len(proof['matched_quote']) > 500 or proof['matched_quote'] not in proof['excerpt']):
            return result
        # IO at the originating source may race withdrawal, correction or expiry in Core.
        if not self._refresh_prompt() or fact != self._subject(self._known[scope], subject):
            return result
        result.update(version=fact['version'], evidence=dict(status='available', role='user',
                      verification='excerpt_matched', excerpt=proof['excerpt'], matched_quote=proof['matched_quote']))
        return result

    def handle_tool_call(self, tool_name: str, args: dict, **kwargs) -> str:
        try:
            clean = strip_model_supplied_bindings(args)
            if not isinstance(clean, dict):
                result = self._error('invalid_args')
            else:
                result = self._handle(tool_name, clean, kwargs)
        except (ValueError, TypeError, KeyError):
            result = self._error('invalid_args')
        except Exception:
            result = self._error('unavailable')
        try:
            return json.dumps(result, ensure_ascii=False, allow_nan=False)
        except (ValueError, TypeError):
            return json.dumps(self._error('unavailable'))

    def _handle(self, name: str, args: dict, host: dict) -> dict:
        if name not in {'mimi_memory_recall', 'mimi_memory_remember', 'mimi_memory_forget'}:
            return self._error('unknown_tool')
        if not self._ready:
            return self._error('unavailable', detail=self._reason)
        recall = name == 'mimi_memory_recall'
        scope = args.get('scope')
        allowed = self._binding['read_scopes' if recall else 'write_scopes']
        if scope not in allowed:
            return self._error('scope_denied')
        if not recall and not self._primary:
            return self._error('read_only')
        if not recall and not self._author_allowed:
            return self._error('author_mismatch')
        if recall:
            if not self._refresh_prompt():
                return self._error('unavailable')
            self._write_readback_unknown = False
            if 'evidence_subject' in args:
                return self._recall_evidence(scope, args['evidence_subject'], host.get('memory_evidence'))
            return self._projection(scope, self._known[scope]).to_dict()
        readable = self._scope_readable(scope)
        snapshot = None
        if readable:
            try:
                snapshot = self._snapshot(scope)
            except Exception:
                self._known = {}
                self._prompt = ''
                self._selection_report = {}
                return self._error('unavailable')

        subject = args.get('subject_key')
        if not isinstance(subject, str) or not subject.strip():
            return self._error('invalid_args')
        subject = subject.strip().lower()
        if name == 'mimi_memory_remember' and subject.startswith(EXPRESSION_SUBJECT_PREFIX):
            return self._error('expression_requires_observation_facade')
        current = self._subject(snapshot, subject) if snapshot is not None else None
        known = self._subject(self._known.get(scope, {}), subject) if readable else None
        if (snapshot is not None and current
                and any(r['subject_key'] == subject for r in snapshot['tombstones'])
                and name == 'mimi_memory_remember'):
            return self._error('withdrawn', revision=self._revision(snapshot), context=None)
        summary = args.get('summary')
        source_ref = None
        if name == 'mimi_memory_remember':
            if not isinstance(summary, str):
                return self._error('invalid_args')
            summary = ' '.join(summary.split())
            if not summary or len(summary) > 500:
                return self._error('invalid_args')
            binding = self._evidence_binding(scope, summary)
            if 'source_quote' in args:
                quote = args['source_quote']
                if not isinstance(quote, str) or not quote.strip() or len(quote) > 500:
                    return self._error('invalid_args')
                binding['source_quote'] = quote
            authority = host.get('memory_evidence')
            if authority is not None:
                try:
                    ref = authority.capture(**binding)
                except Exception:
                    ref = None
                if is_native_source_ref(ref):
                    source_ref = ref
        # Host request IDs are never accepted from model args. Without one, exact
        # same-session calls are idempotent via a session-bound canonical digest.
        request = host.get('request_key')
        if request is not None and (not isinstance(request, str) or not request.strip()):
            return self._error('invalid_args')
        if request is None:
            canonical = json.dumps([self._session_id, name, scope, subject, summary,
                                    args.get('expected_revision')], sort_keys=True, ensure_ascii=False)
            request = 'mimi_memory:' + hashlib.sha256(canonical.encode()).hexdigest()
        cache_key = (scope, request)
        intent = (name, subject, summary if name == 'mimi_memory_remember' else None,
                  args.get('expected_revision'))
        # Preserve the existing local CAS/replay metadata digest for null-source writes.
        if source_ref is not None:
            intent += (source_ref,)
        expected = args.get('expected_revision')
        if expected is not None and not isinstance(expected, str):
            return self._error('invalid_args')
        if not readable and name == 'mimi_memory_forget':
            if expected is None:
                return self._error('expected_revision_required')
            return self._error('scope_read_required')
        correction = current is not None
        method = 'withdraw_context' if name == 'mimi_memory_forget' else 'upsert_context'
        payload = dict(subject_key=subject, request_key=request,
                       expected_version=known['version'] if known else (0 if readable or expected is None else None),
                       expected_scope_revision=expected)
        if method == 'upsert_context':
            payload.update(summary=summary, lifecycle='active', source='hermes:mimi_memory', source_ref=source_ref)
            if expected is None:
                payload['expected_version'] = 0
        if cache_key in self._requests:
            old_method, old_payload, original_intent = self._requests[cache_key]
            if intent != original_intent:
                return self._error('idempotency_conflict',
                                   revision=self._revision(snapshot) if snapshot is not None else None,
                                   context=None)
            method, payload = old_method, old_payload
        if readable:
            metadata_key = hashlib.sha256(json.dumps(
                [self._binding['owner_ref'], scope, request], ensure_ascii=True).encode('utf-8')).hexdigest()
            intent_digest = hashlib.sha256(json.dumps(intent, ensure_ascii=True).encode('utf-8')).hexdigest()
            try:
                metadata = self._request_metadata(metadata_key) if expected is not None else None
            except (OSError, ValueError, TypeError):
                return self._error('unavailable')
            if metadata is not None:
                if metadata['intent_digest'] != intent_digest:
                    return self._error('idempotency_conflict', context=None)
                payload['expected_version'] = metadata['expected_version']
            # Only Core's durable, bound lookup can establish replay success. This is
            # deliberately before the local scope/subject CAS and missing-CAS fences.
            digest = memory_payload_digest(method, payload, owner_ref=self._binding['owner_ref'], scope=scope)
            status = self._port(scope).replay_status(request, digest)
            if (not isinstance(status, dict) or set(status) != {'state'}
                    or status['state'] not in ('recorded', 'conflict', 'unknown')):
                return self._error('unavailable')
            if status['state'] == 'conflict':
                return self._error('idempotency_conflict', revision=self._revision(snapshot), context=None)
            if status['state'] == 'recorded':
                result = self._finish(scope, self._error('already_recorded', context=None),
                                      correction, operation=method)
                self._requests[cache_key] = (method, payload, intent)
                return result
            if (correction or name == 'mimi_memory_forget') and expected is None:
                return self._error('expected_revision_required')
            if expected is not None and expected != self._revision(snapshot):
                return self._error('version_conflict', revision=self._revision(snapshot), context=None)
            # Keep the separately observed subject version as an additional CAS fence.
            if current and (known is None or known['version'] != current['version']):
                return self._error('version_conflict', revision=self._revision(snapshot), context=None)
            # Persist the original CAS before dispatch, including when the host loses
            # the acknowledgement. No summaries, subjects, raw keys or receipts persist.
            try:
                metadata = (self._request_metadata(metadata_key, dict(
                    intent_digest=intent_digest, expected_version=payload['expected_version']))
                    if expected is not None else dict(intent_digest=intent_digest, expected_version=0))
            except (OSError, ValueError, TypeError):
                return self._error('unavailable')
            if metadata['intent_digest'] != intent_digest:
                return self._error('idempotency_conflict', context=None)
            payload['expected_version'] = metadata['expected_version']
        receipt = getattr(self._port(scope), method)(**payload)
        result = self._finish(scope, receipt, correction, operation=method)
        if result.get('success'):
            self._requests[cache_key] = (method, payload, intent)
        return result

    def _request_metadata(self, key: str, reserve: dict | None = None) -> dict | None:
        # This is transport replay metadata, never a memory/receipt authority.
        # Lock + atomic replace preserve disjoint sessions and interrupted writes.
        home = Path(self._binding['home'])
        path = home / 'mimi_memory_replay.json'
        if reserve is None and not path.exists():
            return None
        flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW
        with os.fdopen(os.open(str(path) + '.lock', flags, 0o600), 'r+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            except FileNotFoundError:
                entries = {}
            else:
                with os.fdopen(fd) as source:
                    entries = json.load(source)
            if not isinstance(entries, dict):
                raise ValueError('invalid_replay_metadata')
            record = entries.get(key)
            if record is not None:
                if (not isinstance(record, dict) or set(record) != {'intent_digest', 'expected_version'}
                        or not isinstance(record['intent_digest'], str) or len(record['intent_digest']) != 64
                        or type(record['expected_version']) is not int or record['expected_version'] < 0):
                    raise ValueError('invalid_replay_metadata')
                return record
            if reserve is None:
                return None
            entries[key] = reserve
            fd, temporary = tempfile.mkstemp(prefix='.mimi-replay-', dir=home)
            try:
                with os.fdopen(fd, 'w') as output:
                    json.dump(entries, output, sort_keys=True, separators=(',', ':'))
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(temporary, path)
                directory = os.open(home, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            return reserve

    def _finish(self, scope: str, receipt: dict, corrected: bool, *,
                operation: str = 'upsert_context') -> dict:
        if not isinstance(receipt, dict) or type(receipt.get('applied')) is not bool:
            return self._error('unavailable')
        context = receipt.get('context')
        if context is not None and (not isinstance(context, dict)
                or context.get('owner_ref') != self._binding['owner_ref'] or context.get('scope') != scope):
            return self._error('unavailable')
        try:
            json.dumps(receipt, allow_nan=False)
        except (ValueError, TypeError):
            return self._error('unavailable')
        # Reading after a write may fail; preserve the durable receipt as such.
        # Write-only scopes cannot be read back and do not invalidate read scopes.
        if self._scope_readable(scope):
            try:
                self._refresh_scope(scope)
                revision = self._revision(self._known[scope])
            except Exception:
                revision = None
                # An acknowledged write invalidates the old prompt even if readback fails.
                self._known.pop(scope, None)
                self._prompt = ''
                self._selection_report = {}
                self._write_readback_unknown = True
        else:
            raw_rev = receipt.get('revision')
            revision = raw_rev if isinstance(raw_rev, str) else None
        result = deepcopy(receipt)
        result['success'] = result['applied'] or result.get('reason') == 'already_recorded'
        result['revision'] = revision
        context = result.get('context')
        if (context and context.get('lifecycle') == 'withdrawn') or result.get('reason') == 'withdrawn':
            result['validity'] = 'withdrawn'
        elif operation == 'withdraw_context' and (result['success'] or result.get('reason') == 'already_closed'):
            result['validity'] = 'withdrawn'
        else:
            result['validity'] = 'corrected' if corrected else 'active'
        return result

    def on_turn_start(self, turn_number: int, message: str, **kwargs) -> None:
        # Only the current host turn supplies the query. Prefetch stays inert so
        # Hermes cannot retain a second fact body in its per-turn injection cache.
        self._query = message if isinstance(message, str) else ''
        if self._refresh_prompt():
            # An active turn boundary reconciles ALL read scopes before reuse.
            self._write_readback_unknown = False
        author = kwargs.get('author_id')
        self._author_allowed = bool(self._binding) and (
            author is None or author == self._binding['owner_user_id']) and not kwargs.get('author_is_bot', False)

    def on_session_switch(self, new_session_id: str, *, parent_session_id: str = '',
                          reset: bool = False, rewound: bool = False, **kwargs) -> None:
        self._session_id = new_session_id
        self._query = ''
        self._selection_report = {}
        if reset:
            self.initialize(new_session_id, **self._init_kwargs)

    def query_expressions_report(self, scope: str, *, situation: str | Sequence[str] | None = None,
                                 context_tags: Sequence[str] | None = None, limit: int = 8) -> dict:
        """SEAM-03 facade: structured expression query separating empty vs unavailable vs scope_denied."""
        if not self._ready:
            return {
                'status': 'unavailable',
                'ok': False,
                'scope': scope,
                'revision': None,
                'expressions': [],
                'reason': 'unavailable',
                'detail': self._reason or 'not_ready',
            }
        if not isinstance(scope, str) or scope not in self._binding['read_scopes']:
            return {
                'status': 'scope_denied',
                'ok': False,
                'scope': scope,
                'revision': None,
                'expressions': [],
                'reason': 'scope_denied',
            }
        try:
            snapshot = self._snapshot(scope)
        except Exception:
            return {
                'status': 'unavailable',
                'ok': False,
                'scope': scope,
                'revision': None,
                'expressions': [],
                'reason': 'unavailable',
            }
        items = select_expressions(snapshot, situation=situation, context_tags=context_tags, limit=limit)
        return {
            'status': 'ok' if items else 'empty',
            'ok': True,
            'scope': scope,
            'revision': self._revision(snapshot),
            'expressions': items,
            'reason': None,
        }

    def query_expressions(self, scope: str, *, situation: str | Sequence[str] | None = None,
                          context_tags: Sequence[str] | None = None, limit: int = 8,
                          strict: bool = False) -> list[dict]:
        """SEAM-03 facade: read active persona_expression entries from Core, excluding tombstones."""
        report = self.query_expressions_report(scope, situation=situation, context_tags=context_tags, limit=limit)
        if not report['ok']:
            if strict:
                if report['status'] == 'scope_denied':
                    raise PermissionError('scope_denied')
                raise RuntimeError(report.get('reason') or 'unavailable')
            return []
        return report['expressions']

    def record_expression_observation(self, scope: str, entry: dict) -> dict:
        """SEAM-03 facade: record a persona_expression observation via Core's single writer."""
        if not self._ready:
            return {'recorded': False, 'applied': False, 'reason': 'unavailable', 'detail': self._reason}
        if not isinstance(scope, str) or scope not in self._binding['write_scopes']:
            return {'recorded': False, 'applied': False, 'reason': 'scope_denied'}
        if not self._primary:
            return {'recorded': False, 'applied': False, 'reason': 'read_only'}
        if not self._author_allowed:
            return {'recorded': False, 'applied': False, 'reason': 'author_mismatch'}
        try:
            subject_key, normalized, summary = normalize_expression_entry(entry, fallback_scope=scope)
        except ValueError as exc:
            return {'recorded': False, 'applied': False, 'reason': str(exc)}
        if normalized['withdrawn']:
            return {'recorded': False, 'applied': False, 'reason': 'withdrawn',
                    'cue_id': normalized['cue_id'], 'subject_key': subject_key}
        readable = self._scope_readable(scope)
        snapshot = None
        tombstones: set[str] = set()
        if readable:
            try:
                snapshot = self._snapshot(scope)
            except Exception:
                return {'recorded': False, 'applied': False, 'reason': 'unavailable'}
            tombstones = {str(r.get('subject_key') or '').strip().lower() for r in snapshot['tombstones']}
            if subject_key in tombstones or normalized['cue_id'] in tombstones:
                return {'recorded': False, 'applied': False, 'reason': 'withdrawn',
                        'cue_id': normalized['cue_id'], 'subject_key': subject_key,
                        'revision': self._revision(snapshot)}

        request_key = entry.get('request_key')
        if request_key is not None and (not isinstance(request_key, str) or not request_key.strip()):
            return {'recorded': False, 'applied': False, 'reason': 'invalid_args'}

        existing_row = self._subject(snapshot, subject_key) if snapshot is not None else None
        merged = False
        expected_version = 0
        expected_revision = entry.get('expected_revision')
        if expected_revision is not None and not isinstance(expected_revision, str):
            return {'recorded': False, 'applied': False, 'reason': 'invalid_args'}
        metadata_key = None
        intent_digest = None
        if readable and request_key is not None:
            metadata_key = hashlib.sha256(json.dumps(
                [self._binding['owner_ref'], scope, request_key], ensure_ascii=True).encode('utf-8')).hexdigest()
            intent = ('record_expression_observation', subject_key, summary, expected_revision)
            intent_digest = hashlib.sha256(json.dumps(intent, ensure_ascii=True).encode('utf-8')).hexdigest()
            try:
                metadata = self._request_metadata(metadata_key)
            except (OSError, ValueError, TypeError):
                return {'recorded': False, 'applied': False, 'reason': 'unavailable'}
            if metadata is not None:
                if metadata['intent_digest'] != intent_digest:
                    return {'recorded': False, 'applied': False, 'reason': 'idempotency_conflict',
                            'cue_id': normalized['cue_id'], 'revision': self._revision(snapshot)}
                expected_version = metadata['expected_version']
                merged = expected_version > 0
            elif existing_row is not None:
                expected_version = existing_row['version']
                merged = True
        elif existing_row is not None:
            existing = parse_expression_row(existing_row, tombstones=tombstones)
            if existing is None:
                return {'recorded': False, 'applied': False, 'reason': 'expression_conflict',
                        'cue_id': normalized['cue_id'], 'subject_key': subject_key}
            merged_tags = list(dict.fromkeys([*existing['tone_tags'], *normalized['tone_tags']]))
            bumped_weight = round(min(5.0, max(existing['weight'], normalized['weight']) + 0.25), 4)
            merged_entry = {
                'class': EXPRESSION_CLASS,
                'cue_id': normalized['cue_id'],
                'situation_cue': normalized['situation_cue'],
                'style_pattern': normalized['style_pattern'],
                'source_scope': normalized['source_scope'],
                'tone_tags': merged_tags,
                'timestamp': normalized['timestamp'] or existing['timestamp'],
                'weight': bumped_weight,
                'last_used_turn': max(existing['last_used_turn'], normalized['last_used_turn']),
                'withdrawn': False,
            }
            subject_key, normalized, summary = normalize_expression_entry(merged_entry, fallback_scope=scope)
            expected_version = existing_row['version']
            expected_revision = self._revision(snapshot)
            merged = True

        payload = dict(
            subject_key=subject_key,
            summary=summary,
            domain=EXPRESSION_CLASS,
            lifecycle='active',
            importance='low',
            request_key=request_key,
            expected_version=expected_version,
            source='hermes:mimi_memory',
            source_ref=None,
            expected_scope_revision=expected_revision,
        )
        if readable and request_key is not None:
            digest = memory_payload_digest('upsert_context', payload,
                                           owner_ref=self._binding['owner_ref'], scope=scope)
            status = self._port(scope).replay_status(request_key, digest)
            if (not isinstance(status, dict) or set(status) != {'state'}
                    or status['state'] not in ('recorded', 'conflict', 'unknown')):
                return {'recorded': False, 'applied': False, 'reason': 'unavailable'}
            if status['state'] == 'conflict':
                return {'recorded': False, 'applied': False, 'reason': 'idempotency_conflict',
                        'cue_id': normalized['cue_id'], 'revision': self._revision(snapshot)}
            if status['state'] == 'recorded':
                return {'recorded': True, 'applied': False, 'reason': 'already_recorded',
                        'merged': merged, 'cue_id': normalized['cue_id'], 'subject_key': subject_key,
                        'class': EXPRESSION_CLASS, 'category': EXPRESSION_CLASS,
                        'revision': self._revision(snapshot)}
            try:
                reserved = self._request_metadata(metadata_key, dict(
                    intent_digest=intent_digest, expected_version=expected_version))
            except (OSError, ValueError, TypeError):
                return {'recorded': False, 'applied': False, 'reason': 'unavailable'}
            if reserved['intent_digest'] != intent_digest:
                return {'recorded': False, 'applied': False, 'reason': 'idempotency_conflict',
                        'cue_id': normalized['cue_id'], 'revision': self._revision(snapshot)}
            payload['expected_version'] = reserved['expected_version']
        try:
            receipt = self._port(scope).upsert_context(**payload)
        except Exception:
            return {'recorded': False, 'applied': False, 'reason': 'unavailable'}
        result = self._finish(scope, receipt, merged)
        applied = bool(result.get('applied'))
        unchanged = result.get('reason') == 'unchanged'
        ctx = result.get('context') if isinstance(result.get('context'), dict) else {}
        return {
            'recorded': applied or unchanged,
            'applied': applied,
            'unchanged': unchanged,
            'merged': merged,
            'reason': result.get('reason'),
            'cue_id': normalized['cue_id'],
            'subject_key': subject_key,
            'class': EXPRESSION_CLASS,
            'category': EXPRESSION_CLASS,
            'weight': normalized['weight'],
            'version': ctx.get('version'),
            'revision': result.get('revision'),
            'receipt': result,
        }

    def get_compaction_anchors(self, session_scope: str) -> dict:
        """SEAM-03 facade: preserve persona/task/verbatim anchors without resurrecting tombstones."""
        empty = {
            'scope': session_scope,
            'revision': None,
            'persona_anchor': '',
            'active_task_anchor': [],
            'verbatim_anchors': [],
            'persona_identity': '',
            'active_task_commitments': [],
            'cited_verbatim_excerpts': [],
            'withdrawn_keys': [],
        }
        if not self._ready:
            return dict(empty, status='unavailable')
        if not isinstance(session_scope, str) or session_scope not in self._binding['read_scopes']:
            return dict(empty, status='scope_denied')
        try:
            snapshot = self._snapshot(session_scope)
        except Exception:
            return dict(empty, status='unavailable')
        return extract_compaction_anchors(session_scope, snapshot)

    def identity_signature(self) -> dict:
        if self._binding is None:
            try:
                self._binding = read_binding(self._home)
            except (ValueError, OSError):
                return {}
        return {'mimi_memory.owner_ref': self._binding['owner_ref'],
                'mimi_memory.profile': self._binding['profile']}

    def on_pre_compress(self, messages: list[dict] | None = None) -> str:
        """Read-only compaction context: active rules/tasks + withdrawn_keys tombstones.

        Strictly zero Core writes and zero background threads. Returns '' when
        not ready, quarantined, snapshot fails, or all read scopes have no
        active anchors and no tombstones.
        """
        if not self._ready or self._write_readback_unknown:
            return ''
        try:
            snapshots = {scope: self._snapshot(scope) for scope in self._binding['read_scopes']}
            return format_compaction_context(self._binding, snapshots)
        except Exception:
            return ''

    # Every other optional background/write hook inherits the pinned ABC's no-op.
    # This includes prefetch (""), sync_turn, on_session_end, and backup_paths ([]).
