"""Preference gate around the existing native proactive job producer.

U22 owns native scheduler/terminal/tick callsites. It wraps only explicitly bound
proactive jobs, before their original generation/delivery, in place of that
single invocation. Never attach this to an already-delivered terminal event.
No scheduler, network sender, credential reader or default job mapping here.
"""
from dataclasses import dataclass
import hashlib
import json
from ui26_proactive import ProactiveConsumer


def _text(value):
    return isinstance(value, str) and bool(value.strip())


@dataclass(frozen=True)
class NativeSuggestion:
    """Actual native producer output, mapped by U22 from its real run result.

    effective_session_id may differ after native compression/session rotation.
    receipt retains the real provider result; success must not be inferred from
    a terminal status or fabricated content. Failure/uncertain delivery raises.
    """
    effective_session_id: str
    content: str
    receipt: dict

    def completion(self):
        if not _text(self.effective_session_id) or not _text(self.content) or not isinstance(self.receipt, dict):
            raise ValueError('Actual nonempty native suggestion result required')
        json.dumps(self.receipt, allow_nan=False)
        return {'object': 'hermes.native.suggestion', 'session_id': self.effective_session_id,
                'message': {'role': 'assistant', 'content': self.content}, 'native_receipt': self.receipt}


class ProactiveJobHook:
    def __init__(self, preferences, bindings):
        """bindings: native job ID -> callable returning CURRENT trusted identity.

        No user/model/browser payload may define this allowlist. Scope providers
        must reflect current permissions, not a snapshot captured at install.
        """
        self.preferences, self.bindings = preferences, bindings

    def run(self, *, job_id, run_id, session_id, prompt, execute):
        if not all(_text(v) for v in (job_id, run_id, session_id, prompt)) or not callable(execute):
            raise ValueError('Actual native job/run/session/prompt and execution callback required')
        provider = self.bindings.get(job_id)
        if not callable(provider):
            raise PermissionError('Native job is not bound as a proactive suggestion producer')
        identity = provider()
        # ProactiveConsumer performs the authenticated/session gate and Core
        # reservation. Principal is additionally fixed across the second read.
        initial_principal = identity.get('principal') if isinstance(identity, dict) else None
        preferences = self.preferences

        class NativeExecution:
            def suggest(self, target, actual_prompt):
                current = provider()
                if (not isinstance(current, dict) or current.get('authenticated') is not True
                        or current.get('principal') != initial_principal
                        or current.get('profile') != identity.get('profile')
                        or target not in current.get('allowed_sessions', [])):
                    raise PermissionError('Native proactive scope revoked before execution')
                if not preferences.get(initial_principal, current.get('profile'))['values']['proactive_suggestions_enabled']:
                    raise PermissionError('Proactive preference revoked before execution')
                result = execute()
                if not isinstance(result, NativeSuggestion):
                    raise ValueError('Native producer must return its actual NativeSuggestion')
                return result.completion()

        key = 'hermes-job:' + hashlib.sha256(json.dumps([job_id, run_id], ensure_ascii=False,
                                                       separators=(',', ':')).encode()).hexdigest()
        return ProactiveConsumer(preferences, NativeExecution()).propose(
            identity, proposal_id=key, session_id=session_id, prompt=prompt)

    def run_native_job(self, job, *, scheduler, target_session_id, **native_options):
        """Concrete pinned cron.scheduler.run_job adapter, called by U22.

        Install IN PLACE OF run_job at scheduler._run_one_job_body's invocation.
        job.execution_id is the native durable execution ID (not wall time).
        Return a mapping: native_result is the unchanged 4-tuple if execution
        occurred; None means explicit policy skip, which U22 must terminalize as
        a skip, never successful generation. No delivery is performed here:
        the original native body keeps save-output/delivery/teardown ownership.
        Native returns no effective session ID; no session ID is fabricated.
        """
        if not isinstance(job, dict) or not _text(job.get('id')) or not _text(job.get('execution_id')):
            raise ValueError('Native job ID and durable execution_id required')
        if native_options.get('execution_id', job['execution_id']) != job['execution_id']:
            raise ValueError('Native execution identity must match durable job execution')
        native_options['execution_id'] = job['execution_id']
        prompt = job.get('prompt')
        extra = native_options.get('extra_prompt')
        if extra is not None:
            if not _text(extra):
                raise ValueError('Nonempty native extra_prompt required')
            prompt = (prompt or '') + '\n' + extra
        holder = {}

        class NativeFailure(RuntimeError):
            pass

        # Native cron's tuple is not a Session API completion. Its exact output
        # and content are retained under a distinct receipt object.
        class CronSuggestion(NativeSuggestion):
            def completion(self):
                if not _text(self.content):
                    raise NativeFailure('Native job produced no suggestion')
                return {'object': 'hermes.cron.suggestion', 'job_id': job['id'],
                        'execution_id': job['execution_id'], 'target_session_id': target_session_id,
                        'message': {'role': 'assistant', 'content': self.content},
                        'native_output': self.receipt['output']}

        def execute():
            result = scheduler.run_job(job, **native_options)
            holder['native_result'] = result
            if (not isinstance(result, tuple) or len(result) != 4 or type(result[0]) is not bool
                    or not isinstance(result[1], str) or not isinstance(result[2], str)):
                raise ValueError('Invalid native run_job result')
            success, output, response, error = result
            # Native autonomous silence is not a generated proposal. Preserve
            # the original tuple for its existing silent-delivery branch.
            if not success or error or not response.strip() or scheduler._is_cron_silence_response(response):
                raise NativeFailure('Native job failed or produced no suggestion')
            return CronSuggestion('', response, {'output': output})

        try:
            decision = self.run(job_id=job['id'], run_id=job['execution_id'],
                session_id=target_session_id, prompt=prompt, execute=execute)
        except NativeFailure as exc:
            return {'decision': {'allowed': False, 'reason': 'native_no_suggestion',
                                 'status': 'unknown', 'error': str(exc)},
                    'native_result': holder['native_result']}
        return {'decision': decision, 'native_result': holder.get('native_result')}
