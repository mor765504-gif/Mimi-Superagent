# C0 isolated VPS run of the same candidate

I0 prepares commands only and makes no VPS connection. C0 selects the existing
VPS and supplies its exact runtime/source facts. The previously observed live
Core schema18 and Hermes health 0.21.4 do not identify this source combination or
prove API compatibility. Keep that live state separate from this staging run.

After C0 commits the two scoped wiring write sets, use their exact commit IDs.
Transfer those commits through the normal approved repository path. On the VPS,
run the archived script with explicit local source paths, full candidate SHAs,
a NEW short absolute staging directory (Unix sockets need a short path), and an
existing Python 3.11+ interpreter with requirements.txt available:

```sh
bash /path/to/this/candidate/tests/integration/vps/stage-candidate.sh \
  /selected/lab/source "$LAB_SHA" /selected/backend/source "$BACKEND_SHA" \
  /tmp/ui26-a5-selected /selected/python3.11
```

The script uses git archive of the supplied commits, never the working tree or
whole production HOME/environment. It runs the SAME common tests, including the
currently red owner gates, and preserves logs and exits in the separate stage.
No runner/workflow changes or production service activation are part of it.

C0 can send this same script through its selected existing SSH connection. Set
UI26_VPS, UI26_VPS_LAB_SOURCE, UI26_LAB_COMMIT, UI26_VPS_BACKEND_SOURCE,
UI26_BACKEND_COMMIT, UI26_VPS_NEW_STAGE and UI26_VPS_PYTHON explicitly first.
The following command quotes each remote argument and forwards no environment:

```python
import os, shlex, subprocess
keys = ('UI26_VPS_LAB_SOURCE', 'UI26_LAB_COMMIT',
        'UI26_VPS_BACKEND_SOURCE', 'UI26_BACKEND_COMMIT',
        'UI26_VPS_NEW_STAGE', 'UI26_VPS_PYTHON')
remote = shlex.join(['bash', '-s', '--', *(os.environ[key] for key in keys)])
with open('tests/integration/vps/stage-candidate.sh', 'rb') as script:
    subprocess.run(['ssh', '--', os.environ['UI26_VPS'], remote],
                   stdin=script, check=True)
```

For browser inspection of that archived candidate, from stage/lab:

```sh
UI26_PYTHON=/selected/python3.11 python3 tools/run-ui26.py \
  --backend ../backend --state-root /tmp/ui26-a5-browser-selected \
  --factory tests/integration/ui26/isolated_host.py --test-config --port 18260
```

The launcher creates an isolated HOME/HERMES_HOME, whitelists only PATH/LANG/
LC_ALL/TZ/TMPDIR, disables user site packages and opens a single synthetic Core
writer. It starts only this app and its test-only native HTTP boundary/P5 socket.
No LLM child workers or WeCom/Lark/cron/background consumers start. Its ephemeral
browser-session-token stays in the synthetic state root, outside Git/logs.
C0 may use its existing SSH connection to forward ONLY this loopback app port.

For any later live model test, C0 must supply a reviewed host binding factory
using create_application with the existing Core authority, current U07 grants,
and a separately selected model-only interface. Do not copy production env,
profiles or credential files into this stage, or use the fixture factory to claim
live evidence. Credentials remain on the VPS and outside command/log output.
No live factory is guessed or enabled by this delivery.

Independent acceptance stays with C0: dispatch gpt-6-luna high read-only against
these same committed/archived sources and evidence. I0 does not recursively
launch a reviewer or mark this candidate RC_ACCEPTED.
