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

### Wave7 runnable full-native model-only host

`tools/run-ui26-model.py` imports the pinned APIServerAdapter and AIAgent. It
runs the original HTTP handlers, conversation loop, persistence/finalizer and
SessionDB. Its trusted agent-construction hook fixes the selected runtime and
verifies effective platform toolsets, agent tool schemas and fallback chain are
empty. Native safe mode and an explicit empty plugin/tool/MCP/skill configuration
apply only inside a new `/tmp` home. No gateway runner or cron scheduler starts.

U05's actual MimiMemoryProvider/MemoryManager read the same synthetic Core
memory authority. Native Hermes gates passive external-memory prompts with
memory tools; this empty-tool factory explicitly appends that provider's current
passive block through its prompt assembly hook. The original request refresh
patch still rebuilds it. No memory tool or copied memory database is exposed.

Install test-only dependencies from `model-requirements.txt` in the selected
isolated interpreter. Then, from the staged lab root, run:

```sh
"$runtime" -B tools/run-ui26-model.py --python "$runtime" \
  --backend .local/backend --native "$stage/native-patched" \
  --state-root /tmp/ui26-model-a7-new --fake-model --self-check
```

Only the loopback OpenAI-compatible model leaf is fake. The checks traverse
native generation -> saved canonical ID -> actual U13 control PUT -> U14's U01
nonstream next turn -> history/U25 feedback and U05 cross-session memory. Actual
native classes are imported; the AIAgent is not replaced by an AST stub. The
separate `tests/integration/ui26/native-browser-check.mjs` runs the actual UI and
App continuity assertion with `UI26_NATIVE_ROOT` pointing to that isolated copy.
The wave7 browser FAIL after control is retained; a successful API journey does
not close that UI gate.

For C0's selected existing model-only endpoint, omit `--fake-model` and supply
`--model`, `--provider`, `--base-url`, the actual trusted `--context-length`
(native minimum 64000), and `--credential-fd N`. C0 opens that readable inherited
FD from its already-held in-process secret; pass only the FD number in argv.
The launcher scrubs inherited environment and reads/closes the handle in process.
It never writes a credential to config/session/test reports or prints it. There
is no default external endpoint, provider fallback or browser runtime selector.
`--self-check` requests the same hours/turn/App specimen from the selected model;
actual markup/semantics must satisfy its assertions. C0 can also call the
`model_host.build` factory directly and retain the browser session token in
process. The browser-token file is emitted only in explicit fake-model mode.
No real endpoint call was made in worker verification.

### Wave7 actual Workshop candidate and producer wiring

The original U17 gate now has its required trusted factory:

```sh
PYTHONPATH=".:.local/backend:.local/backend/core:tests/integration/ui26" \
  "$runtime" -B tests/features/workshop_hold_stop/real_candidate_gate.py \
  --factory workshop_candidate:workshop_gate --out /tmp/ui26-a7-gate-new.json
```

It builds a disposable local repository and executes real Supervisor processes,
U18 new-attempt/exit/collect, Integration CandidateRun and semantic file/Git
checks, U19 acceptance and U20 atomic Git CAS/readback/reconcile on the same P5
store/authority/socket. It preserves the actual temporary state, candidate
worktree and evidence refs. No GitHub or project repository effect is installed.
U20's original crash-after-CAS receipt scenario remains original-owner evidence.
`workshop-browser-check.mjs` exercises real U19/U20/U21 UI controls against the
same service construction; native account/chat observations there are explicitly
protocol fixtures, and U21's incident input is explicitly synthetic.

`native_producers.py` applies/compares the owner patch composition orders and
runs real native no_agent cron scripts through the actual U08 preference wrapper
and U22 execution/output/terminal/idle-tick hooks. A policy denial is recorded as
native failed/policy_skipped with suppressed delivery and no second run_job;
it is never a successful generation. Producer selectors are distinct host-only
bindings, and the current identity is re-resolved on callbacks. Native execution
IDs/results/coverage are retained without inventing Core attempts or prices.
Source timer capture remains the separate systemd provider and is not executed
by this Mac check. Run it only in a scrubbed isolated process:

```sh
UI26_NATIVE_ROOT="$stage/native-patched" \
UI26_NATIVE_ORIGINAL="$stage/native-original" \
  "$runtime" -B tests/integration/ui26/native_producers.py
```

U07 actual BridgeClient arguments (path/selector/profile/bot_id and existing
trusted UID/GID grants) are accepted by `bind_connection_sources`; it makes no
membership/service changes. Bili uses the actual same-account API collect/follow
methods as installed capabilities, separate from current Core host grants.
`bili_job_factory` returns the restored main's explicit preference/identity/grant/
round_path kwargs without running it. Numeric rating policy/source stays pending.
