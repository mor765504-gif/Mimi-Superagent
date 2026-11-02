# Preserved diagnostic outcomes

Existing original and repair2 evidence was not modified. New raw initial checks
are native-first.log, native.log, native-expanded.log, unknown-check.log and
all dependency-runs/*.log (each records exact child argv/exit/output).
Source imports were acquired individually at the exact Hermes pin, without Git
or a clone; native/sources.json records every downloaded preimage hash/URL.

The system python3 (3.9) initial native import exited 1 on the pinned source's
`str | object` annotation. Python 3.11.16 was already installed and was used for
native lifecycle checks. Initial missing native and Python dependencies were
not reported as product success. The offline python-dotenv install exited 1
(package unavailable); the isolated target install of python-dotenv==1.0.1 and
httpx==0.28.1 plus dependencies exited 0. Exact resolved versions are recorded
in test-dependencies.json; runtime dependency bytes are excluded from delivery.

The first attempted native ingress nested Store's non-reentrant lock and hung.
The read of Store._lock identified threading.Lock, and the terminal ingress was
corrected to resolve scoped evidence before entering record_terminal's lock.
A signal command `kill -TERM 9043 9022` exited 2 with
`operation not permitted` for both PIDs. Tool-session Ctrl-C then returned exit
130 with KeyboardInterrupt from the parent subprocess wait. No successful
measurement/test was inferred from that interrupted run; the captured child
trace was not emitted before interruption. The corrected bounded runs have
completed with actual exit 0. No replacement of Store locking was made.

The lifecycle harness initially encountered macOS /var -> /private/var path
canonicalization and missing script/import dependencies; fixed the harness to
use canonical temporary paths and actual native script files/imports. Native
worker-body mode uses a real created/running execution claim, matching the
native detached-worker entry; the OS/systemd launcher is a separate C0 gate and
is not faked as a successful launcher. No systemd command was executed here.

Expanded tests first failed to prove dead-owner recovery when gateway/status.py
was absent (native recovery correctly failed safe). Retrieved that exact direct
producer dependency; real child exit and native recovery then proved unknown,
not a completed successful run. Original assertions were retained.

The intentionally unpatched native-caller negative reproduction exits 1 on
`run_count: None != 1` after the native worker itself completed successfully.
See unwired-negative.log/json. It isolates missing call-site installation, using
the same Core candidate and original pinned Hermes source; it is not a claim
that the entire old fixed lab/backend baseline was rebuilt or accepted.
