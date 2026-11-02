"""Pinned c07501ec gateway lifecycle/turn hooks. No service install or restart."""
from pathlib import Path
import sys

CHANGES = {
    'gateway/run_startup.py': [(
        '        self._running = True\n        self._install_plugin_message_injector()',
        '        self._running = True\n'
        '        # mimi-orchestration-gateway-v1: same host loop and SessionDB\n'
        '        from mimi_orchestration.gateway import start_gateway as start_managed\n'
        '        await start_managed(self)\n'
        '        self._install_plugin_message_injector()')],
    'gateway/run_shutdown.py': [(
        '        self._stop_task = asyncio.create_task(GatewayRunner._stop_impl(self))',
        '        # mimi-orchestration-gateway-v1: stop dispatch before native drain\n'
        '        from mimi_orchestration.gateway import stop_gateway as stop_managed\n'
        '        await stop_managed(self)\n'
        '        self._stop_task = asyncio.create_task(GatewayRunner._stop_impl(self))')],
    'gateway/run_turn_runner.py': [(
        '                return agent.run_conversation(api_message, **kwargs)',
        '                # mimi-orchestration-gateway-v1: bind only after native ingress ACL\n'
        '                from mimi_orchestration.gateway import gateway_turn\n'
        '                with gateway_turn(self._runner, ctx, agent):\n'
        '                    return agent.run_conversation(api_message, **kwargs)')],
}


def apply_patch(root):
    pending = {}
    for relative, edits in CHANGES.items():
        path = Path(root) / relative
        old = text = path.read_text()
        for anchor, replacement in edits:
            if replacement in text:
                if text.count(replacement) != 1:
                    raise ValueError('ambiguous gateway patch: ' + relative)
                continue
            if text.count(anchor) != 1:
                raise ValueError('unsupported gateway seam: ' + relative)
            text = text.replace(anchor, replacement, 1)
        compile(text, str(path), 'exec')
        if text != old:
            pending[path] = text
    for path, text in pending.items():
        path.write_text(text)
    return [str(path) for path in pending]


if __name__ == '__main__':
    print('\n'.join(apply_patch(sys.argv[1])))
