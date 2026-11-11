"""Bounded ownership of one public-extract/installed-student job checkout.

Embedded before checkout by both workflows so a partial fetch is reclaimable.
No Git calls, historical-run sweep, runtime/evidence deletion or daemon.
"""
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import stat
import subprocess
import sys
import time


def source_path(workspace, name):
    workspace = Path(workspace)
    if not workspace.is_absolute() or workspace.resolve() != workspace:
        raise RuntimeError('noncanonical_workspace')
    if not re.fullmatch(r'(public-extract-[0-9]+-[0-9]+-(ubuntu|macos)-latest|installed-student-[0-9]+-[0-9]+-linux)', name):
        raise RuntimeError('unexpected_checkout_name')
    source = workspace / name
    if source.is_symlink():
        raise RuntimeError('symlink_checkout')
    return source


def identity(source):
    st = source.lstat()
    if not source.is_dir() or source.resolve() != source or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700:
        raise RuntimeError('unsafe_checkout_identity')
    return [st.st_dev, st.st_ino, st.st_uid]


def validate_environment(runner_environment):
    # Workflows pass the GitHub runner.environment context directly, never a
    # workflow input, runner label, or user-configurable environment variable.
    if runner_environment not in ('self-hosted', 'github-hosted'):
        raise RuntimeError('unknown_runner_environment')


def prepare(workspace, name, state, runner_environment='self-hosted'):
    validate_environment(runner_environment)
    source = source_path(workspace, name)
    portable_tools = sys.platform == 'linux' or (shutil.which('lsof') and shutil.which('ps'))
    if runner_environment == 'self-hosted' and (not portable_tools or not shutil.rmtree.avoids_symlink_attacks):
        raise RuntimeError('safe_cleanup_prerequisites_missing')
    source.mkdir(mode=0o700)  # Exclusive. Never adopt a previous checkout.
    record = dict(source=str(source), identity=identity(source),
                  runner_environment=runner_environment)
    with (Path(state) / 'checkout.json').open('x') as out:
        json.dump(record, out)
    if runner_environment == 'self-hosted':
        assert_idle(source)  # Prove visibility before persistent-runner fetch.
    else:
        # mkdir was exclusive and identity proves a canonical caller-owned 0700
        # root. This job never recursively deletes hosted source. The provider
        # owns VM teardown, so no host-wide resource visibility is needed.
        print('CHECKOUT_PREPARE fresh_owned_source provider_teardown')


def linux_assert_idle(source, proc=Path('/proc')):
    """Same-UID process/thread snapshot only. No privileged/global visibility claim.

    The private root excludes ordinary other UIDs, not root, transferred FDs or
    a privileged namespace actor. Job ownership must prevent new source users
    after the owned test group has stopped. No proc contents enter diagnostics.
    """
    identity(source)  # Canonical, owned, private 0700 root is mandatory.
    uid = os.getuid()
    if uid != os.geteuid():
        raise RuntimeError('proc_uid_boundary_mismatch')
    deadline = time.monotonic() + 45
    counts = dict(entries=0, processes=0, tasks=0, descriptors=0)

    def budget(key, limit):
        counts[key] += 1
        if counts[key] > limit or time.monotonic() > deadline:
            raise RuntimeError('proc_probe_bound_exceeded')

    def fail():
        raise RuntimeError('proc_visibility_incomplete')

    # Inodes catch alternate pathname aliases to files still in the checkout.
    inodes = set()
    for directory, dirs, files in os.walk(source, followlinks=False,
                                          onerror=lambda error: fail()):
        for path in [Path(directory), *(Path(directory)/n for n in dirs + files)]:
            budget('entries', 200000)
            st = path.lstat()
            if st.st_uid != uid:
                raise RuntimeError('checkout_owner_mismatch')
            inodes.add((st.st_dev, st.st_ino))

    def read(path, limit):
        with path.open('rb') as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise RuntimeError('proc_probe_bound_exceeded')
        return data

    def status(path):
        data = read(path/'status', 65536).decode('ascii')
        uids = re.search(r'^Uid:\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$', data, re.M)
        state = re.search(r'^State:\s+(\w)', data, re.M)
        if not uids or not state:
            fail()
        return tuple(map(int, uids.groups())), state.group(1)

    def kernel_generation(path, expected_uids):
        # Only an absent exe gets this exception. Both kernel classifications
        # must agree, and normal resource inspection continues for this task.
        fields = read(path/'stat', 65536).rsplit(b')', 1)[1].split()
        data = read(path/'status', 65536).decode('ascii')
        kernel = re.search(r'^Kthread:\s+([01])\s*$', data, re.M)
        if not int(fields[6]) & 0x00200000 or not kernel or kernel.group(1) != '1':
            fail()
        if status(path)[0] != expected_uids:
            fail()
        return fields[19]

    def referenced(text):
        # Match path boundaries, not a similarly named sibling checkout.
        if re.search(re.escape(str(source)) + r'(?=/|[\x00\s]|$)', text):
            raise RuntimeError('active_checkout_resources')

    def link(path):
        target = os.readlink(path)
        referenced(target)
        try:
            st = path.stat()
        except FileNotFoundError:
            # A closed FD is harmless. A vanished cwd/exe is handled by the
            # outer thread-liveness check, rather than treated as visibility.
            if path.parent.name == 'fd':
                return
            raise
        if (st.st_dev, st.st_ino) in inodes:
            raise RuntimeError('active_checkout_resources')
        return target

    try:
        if proc == Path('/proc'):
            if uid not in status(proc/'self')[0]:
                fail()
            mounts = read(proc/'self/mountinfo', 4*1024*1024).decode('utf-8', 'surrogateescape')
            proc_mounts = [line for line in mounts.splitlines() if len(line.split()) > 5 and line.split()[4] == '/proc']
            if len(proc_mounts) != 1 or re.search(r'hidepid=(4|ptraceable)(?:,| |$)', proc_mounts[0]):
                fail()
        # Reading UID/State classifies processes. Other UIDs' command lines,
        # descriptors and mappings are never read.
        for process in proc.iterdir():
            if not process.name.isdecimal():
                continue
            budget('processes', 4096)
            try:
                uids, state = status(process)
                if uid not in uids or state == 'Z':
                    continue
                generation = read(process/'stat', 65536).rsplit(b')', 1)[1].split()[19]
                sockets = set()
                for task in (process/'task').iterdir():
                    budget('tasks', 16384)
                    try:
                        task_uids, task_state = status(task)
                        if task_uids != uids:
                            fail()
                        if task_state == 'Z':
                            continue
                        task_generation = read(task/'stat', 65536).rsplit(b')', 1)[1].split()[19]
                        link(task/'cwd')
                        kernel_exe_absent = False
                        try:
                            link(task/'exe')
                        except FileNotFoundError:
                            # A dangling/unknown executable target is still incomplete.
                            try:
                                os.readlink(task/'exe')
                            except FileNotFoundError:
                                pass
                            else:
                                fail()
                            if kernel_generation(process, uids) != generation:
                                fail()
                            if kernel_generation(task, uids) != task_generation:
                                fail()
                            kernel_exe_absent = True
                        for fd in (task/'fd').iterdir():
                            budget('descriptors', 200000)
                            try:
                                target = link(fd)
                                if target and re.fullmatch(r'socket:\[\d+\]', target):
                                    sockets.add(target[8:-1])
                            except FileNotFoundError:
                                continue  # Concurrent descriptor close.
                        maps = read(task/'maps', 16*1024*1024).decode('utf-8', 'surrogateescape')
                        referenced(maps)
                        for row in maps.splitlines():
                            fields = row.split(None, 5)
                            if len(fields) < 5:
                                fail()
                            major, minor = (int(n, 16) for n in fields[3].split(':'))
                            if (os.makedev(major, minor), int(fields[4])) in inodes:
                                raise RuntimeError('active_checkout_resources')
                        referenced(read(task/'cmdline', 1024*1024).decode('utf-8', 'surrogateescape'))
                        if kernel_exe_absent:
                            if kernel_generation(task, uids) != task_generation:
                                fail()
                            if kernel_generation(process, uids) != generation:
                                fail()
                    except FileNotFoundError:
                        if task.exists():
                            fail()
                if sockets:
                    # Socket FDs expose socketfs inodes, not filesystem inodes.
                    # Read only metadata and match this process's open sockets.
                    unix = read(process/'net/unix', 4*1024*1024).decode('utf-8', 'surrogateescape')
                    for row in unix.splitlines()[1:]:
                        fields = row.split(None, 7)
                        if len(fields) < 7:
                            fail()
                        if fields[6] in sockets and len(fields) == 8:
                            referenced(fields[7])
                if status(process)[0] != uids:
                    fail()
                if read(process/'stat', 65536).rsplit(b')', 1)[1].split()[19] != generation:
                    fail()
            except FileNotFoundError:
                if process.exists():
                    fail()
    except (OSError, ValueError, IndexError, UnicodeError):
        raise RuntimeError('proc_visibility_incomplete') from None


def assert_idle(source):
    if sys.platform == 'linux':
        linux_assert_idle(source)
    else:
        portable_assert_idle(source)


def portable_assert_idle(source):
    # Include cwd, executable, mapped files and all open descriptors. No process
    # is killed here. Incomplete process visibility fails closed.
    probe = subprocess.run(['lsof', '-nP', '+D', str(source), '-Fpn'],
                           capture_output=True, text=True, timeout=60)
    if probe.stderr or probe.returncode not in (0, 1):
        raise RuntimeError('resource_probe_incomplete')
    if probe.stdout or probe.returncode == 0:
        raise RuntimeError('active_checkout_resources')
    # A command-line source reference can outlive its open file descriptor.
    processes = subprocess.run(['ps', '-axo', 'command='], capture_output=True,
                               text=True, timeout=15)
    if processes.returncode or processes.stderr:
        raise RuntimeError('process_probe_incomplete')
    if str(source) in processes.stdout:
        raise RuntimeError('active_checkout_resources')


def cleanup(workspace, name, state, runner_environment='self-hosted'):
    validate_environment(runner_environment)
    source = source_path(workspace, name)
    record = json.loads((Path(state) / 'checkout.json').read_text())
    # Receipts written before this policy belonged to persistent cleanup.
    if record.get('runner_environment', 'self-hosted') != runner_environment:
        raise RuntimeError('checkout_environment_changed')
    if record['source'] != str(source):
        raise RuntimeError('checkout_binding_mismatch')
    if not source.exists():
        print('CHECKOUT_CLEANUP already_absent')
        return
    if identity(source) != record['identity']:
        raise RuntimeError('checkout_identity_changed')
    if runner_environment == 'github-hosted':
        print('CHECKOUT_CLEANUP deferred_provider_teardown_owned_source')
        return
    assert_idle(source)
    if identity(source) != record['identity']:
        raise RuntimeError('checkout_identity_changed')
    shutil.rmtree(source)
    print('CHECKOUT_CLEANUP removed_owned_source')


# A leader stays alive after the runner exits. Its PID reserves the process
# group until the supervisor terminates the group and only then reaps it.
LEADER = '''import os,signal,subprocess,sys
signal.signal(signal.SIGTERM, signal.SIG_IGN)
result=subprocess.run(sys.argv[2:], preexec_fn=lambda: signal.signal(signal.SIGTERM, signal.SIG_DFL))
os.write(int(sys.argv[1]),str(result.returncode).encode()+b"\\n")
while True: signal.pause()
'''


def supervise(command):
    reader, writer = os.pipe()
    child = subprocess.Popen([sys.executable, '-c', LEADER, str(writer), *command],
                             pass_fds=(writer,), start_new_session=True)
    os.close(writer)
    def interrupted(signum, frame):
        raise InterruptedError('job_test_cancelled')
    previous = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        while True:
            ready, _, _ = select.select([reader], [], [], 1)
            if ready:
                value = os.read(reader, 64).strip()
                if not value:
                    raise RuntimeError('test_leader_exited_without_result')
                return int(value)
    finally:
        # Ignore repeated cancellation until this bounded teardown finishes.
        for sig in previous:
            signal.signal(sig, signal.SIG_IGN)
        try:
            os.killpg(child.pid, signal.SIGTERM)
            time.sleep(1)
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        finally:
            child.wait(timeout=5)
            os.close(reader)
            for sig, handler in previous.items():
                signal.signal(sig, handler)


if __name__ == '__main__':
    if sys.argv[1] == 'run':
        sys.exit(supervise(sys.argv[2:]))
    if sys.argv[1] in ('prepare', 'cleanup') and len(sys.argv) != 6:
        raise SystemExit('explicit_runner_environment_required')
    if sys.argv[1] == 'prepare':
        prepare(*sys.argv[2:])
    elif sys.argv[1] == 'cleanup':
        cleanup(*sys.argv[2:])
    else:
        raise SystemExit('unknown_checkout_operation')
