#!/usr/bin/env python3
"""Tool progress as one collapsible Chinese card per turn on Feishu/Lark.

Usage: python3 patch_hermes_feishu_task_cards.py HERMES_SOURCE_ROOT [--check]

Hermes' native task-card lane (gateway/run_turn*.py) is adapter-agnostic but only
switched on for Slack. This patch
- lets the gateway enable it for Platform.FEISHU too (the text progress lane is then
  skipped for tool start/finish, exactly as for Slack);
- gives the Feishu adapter the four lane methods, delegating to
  ``assisthub_task_cards.py`` (copied from deploy/hermes/feishu_task_cards.py), plus the
  brand logos in ``assisthub_card_icons/`` (from deploy/hermes/feishu_icons/).
Set HERMES_FEISHU_TASK_CARDS=0 in the gateway environment to turn it off again.
If a card send fails the gateway falls back to its editable text update.

Refuses source drift; --check validates without writing. All files or none.
Never installs or restarts a service; rerun after every Hermes upgrade.
"""
import argparse
from pathlib import Path
import sys
import tempfile
import os

MARKER = 'assisthub-feishu-task-cards-v1'
HERE = Path(__file__).resolve().parent
MODULE_SRC = HERE / 'feishu_task_cards.py'
RUN_TURN = 'gateway/run_turn.py'
ADAPTER = 'plugins/platforms/feishu/adapter.py'
MODULE_DEST = 'plugins/platforms/feishu/assisthub_task_cards.py'
ICONS_SRC = HERE / 'feishu_icons'
ICONS_DEST = 'plugins/platforms/feishu/assisthub_card_icons'

RUN_TURN_OLD = '''        if (
            source.platform == Platform.SLACK
            and hasattr(adapter, "native_task_cards_enabled")
'''
RUN_TURN_NEW = '''        if (
            source.platform in (Platform.SLACK, Platform.FEISHU)  # %s
            and hasattr(adapter, "native_task_cards_enabled")
''' % MARKER

ADAPTER_ANCHOR = '''    async def edit_message(self, chat_id: str, message_id: str, content: str, *, finalize: bool = False) -> SendResult:
'''
ADAPTER_BLOCK = '''    # %s: tool progress as one collapsible Chinese card per turn.
    @staticmethod
    def _assisthub_task_cards():
        import importlib.util as _ilu
        import os as _os
        import sys as _sys
        mod = _sys.modules.get("assisthub_task_cards")
        if mod is None:
            spec = _ilu.spec_from_file_location(
                "assisthub_task_cards", _os.path.join(_os.path.dirname(__file__), "assisthub_task_cards.py"))
            mod = _ilu.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _sys.modules["assisthub_task_cards"] = mod
        return mod

    def native_task_cards_enabled(self) -> bool:
        return self._assisthub_task_cards().enabled()

    def native_task_card_destination_supported(self, chat_id, *, reply_to=None, metadata=None) -> bool:
        return True

    async def send_native_task_card_progress(self, chat_id, tasks, *, title="", reply_to=None, metadata=None,
                                             fallback_text=None):
        return await self._assisthub_task_cards().send_progress(self, chat_id, tasks, reply_to, metadata)

    async def stop_native_task_card_progress(self, chat_id, *, reply_to=None, metadata=None) -> None:
        await self._assisthub_task_cards().stop_progress(self, chat_id, reply_to, metadata)

''' % MARKER


def plan(root):
    """-> {relative path: new text}, or raise ValueError on drift."""
    out = {}
    run_turn = (root / RUN_TURN).read_text(encoding='utf-8')
    if MARKER not in run_turn:
        if run_turn.count(RUN_TURN_OLD) != 1:
            raise ValueError('%s: Slack task-card gate not found exactly once' % RUN_TURN)
        out[RUN_TURN] = run_turn.replace(RUN_TURN_OLD, RUN_TURN_NEW, 1)
    adapter = (root / ADAPTER).read_text(encoding='utf-8')
    if MARKER not in adapter:
        if adapter.count(ADAPTER_ANCHOR) != 1:
            raise ValueError('%s: edit_message anchor not found exactly once' % ADAPTER)
        if 'def send_native_task_card_progress' in adapter:
            raise ValueError('%s: already has a native task-card lane; refusing to shadow it' % ADAPTER)
        new = adapter.replace(ADAPTER_ANCHOR, ADAPTER_BLOCK + ADAPTER_ANCHOR, 1)
        compile(new, ADAPTER, 'exec')
        out[ADAPTER] = new
    module = MODULE_SRC.read_text(encoding='utf-8')
    dest = root / MODULE_DEST
    if not dest.exists() or dest.read_text(encoding='utf-8') != module:
        compile(module, MODULE_DEST, 'exec')
        out[MODULE_DEST] = module
    for png in sorted(ICONS_SRC.glob('*.png')):
        rel = '%s/%s' % (ICONS_DEST, png.name)
        data = png.read_bytes()
        if not (root / rel).exists() or (root / rel).read_bytes() != data:
            out[rel] = data
    return out


def _write(path, text):
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name + '.')
    with os.fdopen(fd, 'wb') as f:
        f.write(text if isinstance(text, bytes) else text.encode('utf-8'))
    os.chmod(tmp, mode)
    if path.exists():
        st = path.stat()
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except PermissionError:
            pass
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('root')
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args(argv)
    root = Path(args.root)
    try:
        changes = plan(root)
    except (OSError, ValueError) as exc:
        print('refused: %s' % exc, file=sys.stderr)
        return 1
    if args.check:
        print('check ok: %s' % (', '.join(sorted(changes)) or 'already patched'))
        return 0
    for rel, text in changes.items():
        _write(root / rel, text)
    print('patched: %s' % (', '.join(sorted(changes)) or 'nothing (already patched)'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
