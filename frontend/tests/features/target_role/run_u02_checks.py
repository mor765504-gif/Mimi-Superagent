"""Run unchanged U02 checks against actual U01; redirect only report writes here.

The U02 checker writes its patch/evidence even in non-overlay mode. No producer
source is replaced, and no file in the U02 worktree is modified by this runner.
"""
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parents[3]
U02 = ROOT.parent / 'U02'
TESTS = U02 / 'tests/features/groups'
DEST = ROOT / 'tests/features/target_role/evidence/repair-attempt2/u02-check-output'


def main():
    mode = sys.argv[1]
    sys.path.insert(0, str(TESTS))
    original = Path.write_text

    def report_write(path, data, *args, **kwargs):
        if path.is_relative_to(TESTS):
            if path.name != 'u01-membership-binding.patch' and path.parent != TESTS / 'evidence':
                raise AssertionError('Unexpected U02 mutation: ' + str(path))
            DEST.mkdir(parents=True, exist_ok=True)
            path = DEST / path.name
        return original(path, data, *args, **kwargs)

    Path.write_text = report_write
    if mode == 'binding':
        sys.argv = [str(TESTS / 'check_u01_binding.py')]
        runpy.run_path(sys.argv[0], run_name='__main__')
    elif mode == 'consumer':
        sys.argv = [str(TESTS / 'test_u01_consumer.py'), '-v']
        runpy.run_path(sys.argv[0], run_name='__main__')
    else:
        raise ValueError(mode)


if __name__ == '__main__':
    main()
