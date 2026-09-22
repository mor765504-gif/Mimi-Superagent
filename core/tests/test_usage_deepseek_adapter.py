"""Exercises assisthub_core.usage.deepseek_adapter against the real
bridge/deepseek_bridge.py (imported read-only; this test never modifies it),
using a bridge/test_bridge.py-style FakeChat opener so no network call is
ever made.
"""
import io
import json
import sqlite3
import sys
import unittest
import urllib.request
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[2] / "bridge"
sys.path.insert(0, str(BRIDGE_DIR))
import deepseek_bridge  # noqa: E402

from assisthub_core.usage import deepseek_adapter  # noqa: E402

SCHEMA = Path(__file__).resolve().parents[1] / "assisthub_core" / "schema_v1.sql"


def _conn():
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA.read_text())
    return db


class _Ctx:
    def __init__(self, resp):
        self.resp = resp

    def __enter__(self):
        return self.resp

    def __exit__(self, *a):
        return False


class FakeChat:
    """Stands in for api.deepseek.com; same shape as bridge/test_bridge.py's
    FakeChat, kept local so this lane's tests never depend on that other
    lane's test file."""

    def __init__(self, content='{}', finish='stop'):
        self.content, self.finish, self.requests = content, finish, []

    def __call__(self, request, timeout=60):
        self.requests.append((request.full_url, json.loads(request.data)))
        body = {'id': 'chatcmpl-999', 'model': 'deepseek-flash',
                'choices': [{'finish_reason': self.finish, 'message': {'role': 'assistant', 'content': self.content}}],
                'usage': {'prompt_tokens': 120, 'completion_tokens': 40, 'prompt_cache_hit_tokens': 20}}
        return _Ctx(io.BytesIO(json.dumps(body).encode()))


def _request():
    payload = {'model': 'gpt-5.6-terra', 'input': 'hi'}
    return urllib.request.Request('https://api.openai.com/v1/responses',
                                  data=json.dumps(payload).encode(), method='POST')


class DeepSeekAdapterTest(unittest.TestCase):
    def test_wrapped_open_records_usage_and_returns_unchanged_response(self):
        db = _conn()
        bridge = deepseek_bridge.DeepSeekBridge(key='k', opener=FakeChat())
        wrapped = deepseek_adapter.wrap(bridge, subsystem="shadow", sink=db)

        response = wrapped(_request())

        body = json.loads(response.read())
        self.assertEqual(body['model'], 'gpt-5.6-terra')  # caller-visible bytes unaffected
        self.assertEqual(body['usage']['input_tokens'], 120)

        row = db.execute(
            "SELECT subsystem, provider, requested_model, input_tokens, output_tokens, "
            "cached_input_tokens FROM usage_ledger"
        ).fetchone()
        self.assertEqual(row, ("shadow", "deepseek", "gpt-5.6-terra", 120, 40, 20))

    def test_bridge_itself_is_not_mutated(self):
        bridge = deepseek_bridge.DeepSeekBridge(key='k', opener=FakeChat())
        deepseek_adapter.wrap(bridge, subsystem="shadow", sink=_conn())
        # wrap() never assigns onto the bridge instance -- no instance
        # attribute named "open" was created by calling it.
        self.assertNotIn("open", bridge.__dict__)

    def test_survives_a_recording_failure_and_still_returns_response(self):
        bridge = deepseek_bridge.DeepSeekBridge(key='k', opener=FakeChat())

        class FailingSink:
            pass

        wrapped = deepseek_adapter.wrap(bridge, subsystem="shadow", sink=FailingSink())
        response = wrapped(_request())  # must not raise
        body = json.loads(response.read())
        self.assertEqual(body['usage']['input_tokens'], 120)


if __name__ == "__main__":
    unittest.main()
