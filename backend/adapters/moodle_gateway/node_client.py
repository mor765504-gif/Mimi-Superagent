"""Host-configured JSONL subprocess boundary; never invoke a shell."""
import json
import logging
import subprocess
from collections.abc import Mapping, Sequence
from uuid import uuid4
from . import contract

_LOG = logging.getLogger(__name__)


def protocol_failure(request_id, code):
    return dict(protocol_version=contract.PROTOCOL_VERSION, request_id=request_id,
                outcome='unavailable', data=None, coverage_gaps=[], evidence=[],
                error={'code': code, 'message': {
                    'gateway_timeout': 'Gateway timed out',
                    'gateway_exit': 'Gateway process failed',
                    'gateway_protocol_error': 'Gateway protocol rejected',
                }[code]})


class NodeGatewayClient:
    def __init__(self, argv: Sequence[str], *, timeout_s: float = 120,
                 max_output_bytes: int = 8*1024*1024, env: Mapping | None = None,
                 runner=subprocess.run):
        if isinstance(argv, (str, bytes)) or not argv or any(not isinstance(a, str) or not a for a in argv):
            raise ValueError('Host argv must be a nonempty sequence of strings')
        if timeout_s <= 0 or type(max_output_bytes) is not int or max_output_bytes <= 0:
            raise ValueError('Host process limits must be positive')
        self.argv = list(argv)
        self.timeout_s, self.max_output_bytes = timeout_s, max_output_bytes
        self.env = None if env is None else dict(env)
        self.runner = runner

    def call(self, operation: str, params: dict, *, request_id: str | None = None) -> dict:
        rid = request_id if isinstance(request_id, str) and request_id.strip() else str(uuid4())
        try:
            if request_id is not None and rid != request_id:
                raise ValueError('Invalid request ID')
            request = contract.validate_request(dict(protocol_version=contract.PROTOCOL_VERSION,
                request_id=rid, operation=operation, params=params))
            proc = self.runner(self.argv, input=json.dumps(request, ensure_ascii=False, allow_nan=False)+'\n',
                               shell=False, capture_output=True, text=True, encoding='utf-8',
                               timeout=self.timeout_s, env=self.env, check=False)
            stderr = proc.stderr or ''
            _LOG.debug('Gateway exit_code=%s stderr_length=%s', proc.returncode, len(stderr))
            if proc.returncode:
                return protocol_failure(rid, 'gateway_exit')
            output = proc.stdout or ''
            if isinstance(output, bytes):
                raw = output
                output = raw.decode('utf-8')
            else:
                raw = output.encode('utf-8')
            if len(raw) > self.max_output_bytes or len(output.splitlines()) != 1:
                raise ValueError('Invalid JSONL framing/size')
            reply = contract.validate_result(json.loads(output))
            if reply['request_id'] != rid:
                raise ValueError('Mismatched request')
            return reply
        except subprocess.TimeoutExpired:
            return protocol_failure(rid, 'gateway_timeout')
        except OSError:
            return protocol_failure(rid, 'gateway_exit')
        except (ValueError, TypeError, AttributeError):
            return protocol_failure(rid, 'gateway_protocol_error')
