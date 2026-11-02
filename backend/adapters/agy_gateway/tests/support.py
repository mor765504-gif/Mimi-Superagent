import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile

from adapters.agy_gateway.server import Config, Gateway

FAKE = Path(__file__).with_name('fake_agy.py')
SCHEMA = {'type': 'object', 'properties': {'ok': {'type': 'boolean'}}, 'required': ['ok'],
          'additionalProperties': False}


def make_config(root, **changes):
    binary = Path(root) / 'agy'
    binary.write_text('#!/bin/sh\nexec %s %s "$@"\n' % (sys.executable, FAKE))
    binary.chmod(0o755)
    for name in ('work', 'schemas'):
        (Path(root) / name).mkdir(exist_ok=True)
    data = {'binary': str(binary), 'expected_version': '1.2.17',
            'argv': ['--agent', 'assisthub-inference', '--model', '{model}', '--input-format', 'stream-json',
                     '--output-format', 'stream-json', '--json-schema', '{schema_file}'],
            'input_line': {'event': 'user', 'message': {'role': 'user', 'content': '{prompt}'}},
            'models': ['gemini-3.8-flash-medium', 'gemini-3.8-flash-high'],
            'max_sessions': 2, 'idle_seconds': 30, 'default_timeout': 20,
            'workdir': str(Path(root) / 'work'), 'schema_dir': str(Path(root) / 'schemas')}
    data.update(changes)
    return Config(data)


class GatewayFixture:
    """Real gateway on a temporary socket, backed by the fake agy."""

    async def start(self, **changes):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = make_config(self.tmp.name, **changes)
        self.gateway = Gateway(self.config)
        self.socket = os.path.join(self.tmp.name, 'agy.sock')
        self.writers = []
        ready = asyncio.Event()
        self.task = asyncio.ensure_future(self.gateway.serve(self.socket, ready))
        await ready.wait()
        return self

    async def connect(self):
        reader, writer = await asyncio.open_unix_connection(self.socket, limit=1024 * 1024)
        self.writers.append(writer)
        async def ask(message):
            writer.write((json.dumps(message) + '\n').encode())
            await writer.drain()
            line = await reader.readline()
            return json.loads(line) if line else None
        return ask, writer

    async def stop(self):
        for writer in self.writers:
            writer.close()
        for _ in range(50):
            if self.gateway.active == 0:
                break
            await asyncio.sleep(0.1)
        self.task.cancel()
        try:
            await self.task
        except asyncio.CancelledError:
            pass
        self.tmp.cleanup()
