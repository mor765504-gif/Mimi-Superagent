"""One synthetic JSONL request, no provider/network/auth access."""
import json
import sys
from adapters.moodle_gateway.contract import validate_request
from adapters.moodle_gateway.tests.fakes import FakeNode
request = validate_request(json.loads(sys.stdin.readline()))
reply = FakeNode().call(request['operation'], request['params'], request_id=request['request_id'])
sys.stdout.write(json.dumps(reply) + '\n')
