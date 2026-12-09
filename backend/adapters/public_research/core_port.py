"""Research persistence over the worker socket; scope is host configuration."""
from assisthub_core.core_protocol import CoreClient, CoreError


class CoreResearchPort:
    def __init__(self, socket_path, *, scope='secretary'):
        self.client = CoreClient(socket_path)
        self.scope = scope

    def _call(self, op, **args):
        try:
            return self.client.research(op, args, scope=self.scope)
        except CoreError as error:
            # Preserve the service's cancellation race handling, without swallowing
            # any other rejection or ambiguous transport outcome.
            if str(error) == 'SERVICE_REJECTED: stale_attempt':
                raise ValueError('stale_attempt') from error
            raise

    def create_research_request(self, operation, request_key, payload):
        return self._call('create_research_request', operation=operation,
                          request_key=request_key, payload=payload)

    def begin_attempt(self, execution_id, expected_generation=0):
        return self._call('begin_attempt', execution_id=execution_id,
                          expected_generation=expected_generation)

    def attempt_active(self, execution_id, attempt_id, generation):
        return self._call('attempt_active', execution_id=execution_id,
                          attempt_id=attempt_id, generation=generation)

    def record_research_result(self, execution_id, attempt_id, generation, result):
        return self._call('record_research_result', execution_id=execution_id,
                          attempt_id=attempt_id, generation=generation, result=result)

    def record_usage_refs(self, execution_id, attempt_id, generation, usage_refs):
        return self._call('record_usage_refs', execution_id=execution_id,
                          attempt_id=attempt_id, generation=generation, usage_refs=usage_refs)

    def read_research_result(self, execution_id):
        return self._call('read_research_result', execution_id=execution_id)

    def cancel_research_request(self, execution_id):
        return self._call('cancel_research_request', execution_id=execution_id)
