"""Opt-in, content-free Linux observations of the existing owned Chrome launch."""
import json
import os
from pathlib import Path
import sys

ROLES = ('browser', 'shell', 'zygote', 'gpu', 'renderer', 'utility', 'other')
FILES = ('Local State', 'First Run', 'SingletonLock', 'Default/Preferences', 'DevToolsActivePort')
FLAGS = ('--headless=new', '--no-first-run', '--disable-background-networking',
         '--no-proxy-server', '--remote-debugging-port=0')


def _read(path, limit=4096):
    with path.open('rb') as stream:
        return stream.read(limit)


def _process(proc, pid, profile=None):
    base = proc / str(pid)
    # stat's comm is arbitrary text, potentially containing spaces/parentheses.
    fields = _read(base/'stat').rsplit(b')', 1)[1].split()
    state = fields[0].decode('ascii')
    if state not in ('R', 'S', 'D', 'Z', 'T', 't', 'I', 'X', 'P'):
        state = 'other'
    args = _read(base/'cmdline', 4096).split(b'\0')
    name = Path(os.readlink(base/'exe')).name
    role = 'shell' if name in ('bash', 'sh', 'dash') else 'other'
    if name in ('chrome', 'chromium', 'chromium-browser'):
        role = 'browser'
    for arg in args:
        if arg.startswith(b'--type='):
            role = {b'zygote':'zygote', b'gpu-process':'gpu', b'renderer':'renderer',
                    b'utility':'utility'}.get(arg[7:], 'other')
    wchan = _read(base/'wchan', 128)
    wait = 'futex' if b'futex' in wchan else 'poll' if any(x in wchan for x in (b'poll', b'epoll')) else 'child' if b'wait' in wchan else 'other'
    return {'state':state, 'role':role, 'wait':wait,
            'profile_matches':profile is not None and ('--user-data-dir='+str(profile)).encode() in args,
            'cpu_ticks':int(fields[11])+int(fields[12]), 'threads':int(fields[17]),
            'start_ticks':int(fields[19]), 'rss_pages':max(0, int(fields[21])),
            'flags':sum(1 << i for i, flag in enumerate(FLAGS) if flag.encode() in args)}


class StartupProbe:
    """Four samples, at 0/1/5/end seconds. No scans of unrelated processes."""
    def __init__(self, process, portfile, proc=Path('/proc')):
        self.process, self.portfile, self.proc = process, portfile, proc
        self.samples = []
        self.start_ticks = None
        self.next_index = 0

    def observe(self, elapsed, *, final=False):
        thresholds = (0, 1, 5)
        if not final and (self.next_index >= len(thresholds) or elapsed < thresholds[self.next_index]):
            return
        if not final:
            self.next_index += 1
        sample = {'elapsed_ms':round(elapsed*1000), 'observation':'unavailable',
                  'profile_bits':sum(1 << i for i, name in enumerate(FILES)
                                     if (self.portfile.parent/name).exists() or (self.portfile.parent/name).is_symlink()),
                  'main':None, 'children':[], 'children_truncated':False}
        try:
            main = _process(self.proc, self.process.pid, self.portfile.parent)
            if self.start_ticks is None:
                self.start_ticks = main['start_ticks']
            if main['start_ticks'] != self.start_ticks:
                sample['observation'] = 'identity_changed'
            else:
                sample.update(observation='observed', main=main)
                # Main-thread children only; intentionally not a global PID scan.
                children = _read(self.proc/str(self.process.pid)/'task'/str(self.process.pid)/'children', 1024).split()
                sample['children_truncated'] = len(children)>8
                for raw in children[:8]:
                    if not raw.isdigit():
                        continue
                    try:
                        child = _process(self.proc, int(raw))
                        sample['children'].append({'pid':int(raw), **child})
                    except (OSError, ValueError, IndexError):
                        continue
        except (OSError, ValueError, IndexError):
            pass  # Denied/missing procfs is UNKNOWN, never proof of absent children.
        self.samples.append(sample)

    def finish(self, elapsed, outcome):
        self.observe(elapsed, final=True)
        data = {'pid':self.process.pid, 'outcome':outcome, 'samples':self.samples,
                'child_scope':'main_thread_direct'}
        print('MCP_CHROME_PHASES '+json.dumps(data, separators=(',', ':')), file=sys.stderr, flush=True)
