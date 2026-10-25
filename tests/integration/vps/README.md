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

## Attempt6 pinned native stage

After committing the I0 shared delta, C0 can run the following **on the selected
Linux VPS**, as the selected service user, with an unused short staging path:

```sh
bash tests/integration/vps/stage-native.sh \
  /selected/lab/source "$LAB_SHA" /selected/backend/source "$BACKEND_SHA" \
  /selected/hermes/source c07501ec411b5364e5b12b7258c25a6a4c758545 \
  /tmp/u26-a6 /selected/isolated/python3.11
```

The selected runtime needs application requirements plus
`tests/integration/vps/native-requirements.txt`. Install them only in that test
venv, without changing the service runtime. Node must be on the selected PATH.
The script reads exact Git objects for all three inputs, creates new HOME and
HERMES_HOME, composes U01 identity/U05 prompt/U11 guard patches into a marked
source copy, and runs the original owner assertions against the combined
candidate. It preserves the common-suite red gates. Each command has a separate
`.log` and `.exit`; signed synthetic test events, transcript fixtures and SQLite
data remain private in the stage. No environment/profile tree is transferred.
Git archives contain source, carry no xattrs, and do not consume dirty files.

This script exercises the real native Session persistence/SSE functions and
native terminal waiter/guard/effect functions. Its model-generation/API I/O
leaves are test doubles. It is **not** full AIAgent import or real-model evidence.
No model or transcription call is made. The MM check uses the actual Core
issuer: U09 browser references currently fail `exact_current_original_required`;
ASR stays `needs_authorization`, and the external provider is never called.
That is a measured missing native issuer contract, not a successful ASR journey.

## C0 model-only follow-on: exact host requirements

Real model execution is a separate C0-authorized step after the original owner
repairs enter an explicit manifest. Reuse the marked native copy above, a **new**
synthetic native SessionDB, the single synthetic Core Store, and a new private
native API token. Create an empty HOME/HERMES_HOME; do not load production
`config.yaml`, `.env`, profiles, plugins, skills, sessions, jobs or gateway state.
The parent process must use `env -i` with only PATH/LANG/LC_ALL/TZ, the staged
HOME/HERMES_HOME, PYTHONNOUSERSITE and PYTHONDONTWRITEBYTECODE. Keep provider
credentials in C0's separately selected model-only endpoint/service.

The selected native source's real factory is
`gateway.platforms.api_server.APIServerAdapter(PlatformConfig(...))`, then
`await adapter.connect()`, bound to loopback only. Its `_create_agent` calls the
real `run_agent.AIAgent`. A newly generated minimal test config must resolve
`platform_toolsets.api_server` to an empty list, have no MCP servers, no fallback
provider, no gateway platform consumers and no jobs. C0 must verify the effective
toolsets before the first request; `_get_platform_tools` adds MCP defaults unless
the empty selected config has none. Only C0's explicitly selected model/provider,
model-only base URL and a bounded iteration/token policy may be supplied. This
delivery does not guess those missing facts or launch `GatewayRunner` (which can
start unrelated consumers). Retain the existing U05 prompt provider binding to
the synthetic Core authority; don't bypass memory continuity.

Mount the **same** API adapter into the trusted UI host and pass:

- `native_session_stores={(principal, profile): existing_native_session_db}`;
  never create a lab ownership DB. Its native user_id/profile_name are rechecked.
- `approval={transport, action_bindings, native_adapter: adapter,
  identity_for_run, compensation_for_call?}`. `identity_for_run` resolves the
  original native `_RunLaunch` from host facts. A browser flag cannot enroll an
  approval; unsupported tool continuations stay unverified.
- `mm_bindings={(principal,profile): {store, context_factory, grants}}` with the
  already provisioned MMJobStore for the exact U09 media root. The factory must
  return the same job_store/blob_root, the stored task_ref/attempt_id, current
  processing/read authority, provider binding/client, usage/artifact sinks and
  bounded audio ports. `grants` obtains current native signed proofs and explicit
  recovery admission. It must not initialize a populated root or instantiate a
  second recovery owner. Existing school-only issuers cannot authorize U09's
  browser reference/task by changing its source_ref or substituting task IDs.

Required evidence from the real model-only path is one POST/stream, native saved
assistant/user IDs, U13 persisted blocks, a control change, U14's ordinary next
turn with a string canonical ID, U25 save/reopen verification and native history
reload with stable App identity. U01a4 observation/draft and U12a3 composition
must be present first; U17 companions and U07/U08/U22 remain their own gates.
This model-only stage does not authorize transcription, account consumers,
production units, deployment or real external sends.
