"""Install the additive schema hook in pinned Hermes c07501ec's native lifecycle."""
import argparse
from pathlib import Path

MARKER = '# mimi-orchestration-schema-v1'
ANCHOR = '        self._ensure_unique_title_index(cursor)\n'
HOOK = ('        ' + MARKER + '\n'
        '        from mimi_orchestration.schema import migrate as migrate_orchestration\n'
        '        migrate_orchestration(self._conn)\n')


def patch(source):
    if MARKER in source:
        if HOOK + ANCHOR not in source:
            raise ValueError('incomplete orchestration schema patch')
        return source
    if source.count(ANCHOR) != 1 or '    def _init_schema(self):' not in source:
        raise ValueError('unsupported Hermes schema seam')
    return source.replace(ANCHOR, HOOK + ANCHOR)


def apply_patch(root):
    path = Path(root) / 'hermes_state_schema.py'
    old = path.read_text()
    new = patch(old)
    if old == new:
        return False
    path.write_text(new)
    return True


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    print('patched' if apply_patch(parser.parse_args().root) else 'already patched')
