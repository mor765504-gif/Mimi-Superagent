"""Test-only httpx boundary observer. Never changes requests or responses.

Install in the isolated model_host process, before its first native turn. Only
the capability block is retained (as normalized fields + digest); no headers,
URLs, full system prompts, provider/account information or responses are saved.
"""
import hashlib
import json
import re
import threading
from pathlib import Path


class RequestObserver:
    def __init__(self, catalog_path, output):
        from deploy.hermes.ui26_gu_injection import load_catalog_export
        self.bundle = load_catalog_export(catalog_path)
        self.output = Path(output)
        self.records = []
        self.lock = threading.Lock()

    def observe(self, body):
        from deploy.hermes.ui26_gu_injection import build_capability_prompt, capability_context
        # Native OpenAI chat_completions wire body, AFTER SDK request shaping.
        messages = body.get('messages', [])
        system = '\n'.join(m['content'] for m in messages
                           if m.get('role') in ('system', 'developer') and isinstance(m.get('content'), str))
        blocks = re.findall(r'\[mimi-ui capabilities\]\n.*?\[/mimi-ui capabilities\]', system, re.S)
        record = dict(boundary='httpx.Client.send:chat/completions',
                      capability_block_count=len(blocks), tools_count=len(body.get('tools') or []),
                      max_tokens=body.get('max_tokens', body.get('max_completion_tokens')),
                      catalog_digest=self.bundle['catalog_digest'], bundle_digest=self.bundle['bundle_digest'])
        if len(blocks) == 1:
            try:
                context = json.loads(blocks[0].split('\n')[1])
                normalized = capability_context(context, self.bundle)
                record.update(capabilities=normalized,
                              canonical_block_equal=blocks[0] == build_capability_prompt(normalized, self.bundle),
                              injected_block_sha256=hashlib.sha256(blocks[0].encode()).hexdigest())
            except (ValueError, KeyError, TypeError):
                record['parse_error'] = True
        # The only user content association retained is the synthetic Goal id.
        for message in reversed(messages):
            if message.get('role') != 'user' or not isinstance(message.get('content'), str):
                continue
            try:
                goal = json.loads(message['content'].split('\n', 1)[1])
                if isinstance(goal.get('goal_id'), str) and isinstance(goal.get('version'), int):
                    record.update(goal_id=goal['goal_id'], goal_version=goal['version'])
            except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                pass
            break
        with self.lock:
            self.records.append(record)
            self.output.write_text(json.dumps(self.records, indent=2) + '\n')

    def install(self):
        import httpx
        original = httpx.Client.send
        observer = self

        def send(client, request, *args, **kwargs):
            if request.method == 'POST' and request.url.path.endswith('/chat/completions'):
                observer.observe(json.loads(request.content))
            return original(client, request, *args, **kwargs)

        httpx.Client.send = send
        return lambda: setattr(httpx.Client, 'send', original)
