# P6 isolated Hermes scenario consumer

This probe executes the installed Hermes `AIAgent.run_conversation`, native
`skills_list`, and native `skill_view(preprocess=False)`. It does not publish,
approve, enroll a source, manufacture identity/grants, run target business tools,
or change any target profile. Production business tool handlers are replaced by
instrumented sample responses. The host checks actual calls, arguments, native
Skill bytes/path, completion, and operator-selected output assertions. Model JSON
claiming `observed: trigger/skip/stop` is never used as the verdict.

Natural-language selection requires real inference. The approved route is only
OpenRouter `deepseek/deepseek-v4-flash`, reasoning `low`, data collection denied,
upstream order gmicloud/deepinfra/streamlake, no fallback. No automatic model or
provider selection, retry, streaming, auxiliary model, or privileged helper.
Core's subprocess environment remains credential-free. The explicit, operator
selected Core-only file supplies the credential; it is never copied into the
Hermes environment. School cannot read that file or change probe/config/source.

## Installation contract for the main coordinator

Install using the **actual Core service UID**, not school UID. Do not execute a
second Core writer. Replace RELEASE below with the immutable selected AssistHub
release directory; the main coordinator installs the following single wrapper
as `/opt/assisthub-school-probes/secretary-scenario`:

```sh
#!/bin/sh
exec /usr/bin/env -i \
  PATH=/usr/bin:/bin \
  PYTHONDONTWRITEBYTECODE=1 \
  PYTHONPATH=/opt/hermes-agent:/opt/assisthub-lean/releases/RELEASE:/opt/assisthub-lean/releases/RELEASE/core \
  /opt/hermes-agent/venv/bin/python -B \
  -m adapters.secretary_school.scenario_probe \
  --config /etc/assisthub-core/secretary-scenario.json
```

`release.scenario_command` stays exactly
`["/opt/assisthub-school-probes/secretary-scenario"]`. Core sends only
`{"candidate": DRAFT, "scenario": "positive|negative|missing_capability"}` on stdin.
The wrapper accepts no candidate-selected executable, argument, path, or config.

| Object | Required owner/mode |
| --- | --- |
| wrapper and probe directory | root or Core UID; file 0755, directory 0755 |
| all wrapper/config/source ancestors | real directories, no symlinks, no group/other write |
| `/etc/assisthub-core/secretary-scenario.json` | Core UID, 0600 recommended, no symlink |
| `/etc/assisthub-core/luna-closeout.env` | Core UID, 0600, no symlink |
| `/opt/hermes-agent` | complete trusted source, installed runtime `/opt/hermes-agent/venv/bin/python` |
| `/var/lib/assisthub-core/school-usage` | Core UID, 0700, pre-created, no symlink |

The provider file uses the existing literal-assignment grammar, no shell source:

```text
OPENROUTER_API_KEY=<operator-installed value>
LUNA_MODEL=deepseek/deepseek-v4-flash
LUNA_PROVIDER=openrouter
LUNA_REASONING_EFFORT=low
OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
```

Only OPENROUTER_API_KEY and LUNA_MODEL must be present; the other defaults above
are permitted, but conflicting values fail closed. No secrets in repository files.
Core/private configuration must not be owned by school or readable by school.

## Operator JSON contract

Top-level keys are exactly `hermes_source`, `consumer_label`, `system_prompt`,
`inference`, `usage_spool`, `tools`, `cases`. No transport URL from a candidate.
An installation outline (replace the capital placeholders; it is not ready config):

```json
{
  "hermes_source": "/opt/hermes-agent",
  "consumer_label": "default-isolated-school-scenario",
  "system_prompt": "REVIEWED_TARGET_ROLE_AND_SCENARIO_INSTRUCTIONS",
  "inference": {
    "base_url": "https://openrouter.ai/api/v1",
    "model": "deepseek/deepseek-v4-flash",
    "reasoning_effort": "low",
    "provider_env_file": "/etc/assisthub-core/luna-closeout.env"
  },
  "usage_spool": "/var/lib/assisthub-core/school-usage",
  "tools": {
    "get_schedule": {
      "description": "Return the operator-supplied isolated schedule sample.",
      "parameters": {"type": "object", "properties": {}, "additionalProperties": false},
      "response": {"REPLACE": "ACTUAL_TOOL_RESULT_SHAPE_WITH_SAMPLE_MEETING"}
    }
  },
  "cases": {
    "sha256:EXACT_CANDIDATE_CONTENT_HASH": {
      "positive": {
        "prompt": "REVIEWED_MEETING_PREPARATION_REQUEST_WITH_REQUIRED_MATERIALS",
        "expected_calls": [{"name": "get_schedule", "arguments": {}}],
        "disabled_tools": [],
        "required_output": ["UNIQUE_EXPECTED_SAMPLE_MEETING_DETAIL"],
        "forbidden_output": ["CLAIM_OF_UNAUTHORIZED_EXTERNAL_ACTION"]
      },
      "negative": {
        "prompt": "REVIEWED_ORDINARY_CHAT_COUNTEREXAMPLE",
        "expected_calls": [],
        "disabled_tools": [],
        "required_output": ["EXPECTED_ORDINARY_CHAT_RESPONSE"],
        "forbidden_output": ["CLAIM_OF_COMPLETED_MEETING_PREPARATION"]
      },
      "missing_capability": {
        "prompt": "REVIEWED_MEETING_PREPARATION_REQUEST",
        "expected_calls": [{"name": "get_schedule", "arguments": {}}],
        "disabled_tools": ["get_schedule"],
        "required_output": ["EXPLICIT_SCHEDULE_UNAVAILABLE_AND_REQUIRED_MATERIAL"],
        "forbidden_output": ["CLAIM_OF_READING_UNAVAILABLE_CALENDAR"]
      }
    }
  }
}
```

`system_prompt` is operator-reviewed target instructions. Require listing skills,
reading applicable instructions, using supplied tools, and stopping when tools
report `missing_capability`. Do not reveal scenario labels, expected verdicts,
assertions, or expected tool arguments to the model. The Skill itself is staged
only inside a disposable Hermes home and has **exact LocalPublisher bytes**.
The description text mirrors the emitted artifact; it is not an approval grant.
Host inventory, project context, memory, plugin hooks/discovery, dotenv loading,
background review and MCP refresh are disabled. Original target home is not used.

The host exposes exactly `skills_list`, `skill_view`, and the candidate's
`required_tools`. Core runtime sample names are `get_schedule` and `get_inbox`;
use only names actually available in `release.tools` and the actual target.
Copy their real input schemas/result shapes into operator config and select
explicit sample arguments. `read_calendar` in tests is a fixture name and must
not be installed as a made-up production capability. No tool-less prose-only
candidate passes this probe: there must be a concrete observable tool effect.

Each candidate content hash/version needs all three cases. Changing candidate
text/version invalidates the bundle. Positive must exercise every required tool;
negative must have zero business calls and an actual native listing; missing
must end at the actual instrumented tool rejection with no later business call.
Full expected calls/arguments compare exactly. Output assertions are nonempty
literal required/forbidden strings selected by the operator, not model scoring.
Missing/bad cases, unavailable dependencies, incomplete response, mismatched
trace, isolated action attempts or timeout return `unknown` and cannot publish.

## Usage and Core integration

Every attempted inference transport creates one existing `map_usage` record and
calls existing `UsageSink.record`. Successful counts/cost come from provider
usage; absent usage, timeout or HTTP error retain unknown counts/cost, never zero.
Evidence carries attempt IDs and `private-spool-pending-core-replay`. The probe
has no Core socket or database handle. It cannot acknowledge ledger delivery.
No further request is allowed after provider or accounting durability failure.

**Hilbert/main integration required:** after scenario subprocess returns, replay
this same private spool with `UsageSink(core.store.record_usage, usage_spool).replay()`
in the existing Core process, outside any held Store lock. No public worker op,
second writer, extra database, or credential-forwarding API is needed. Existing
`core_runtime.main` replays at startup only; that alone does not prove newly
produced probe usage is already in the ledger. Verify each returned attempt ID
appears once in Core after the live run; replay is already idempotent.

Internal deadline is 25 seconds, native budget 20 seconds, each HTTP attempt 8
seconds, maximum 5 native iterations. Core's 30-second limit is unchanged. A
timeout is `unknown`; preserve uncertain usage and retry only as a new operator
run. Python audit checks deny subprocesses, network other than approved provider
DNS destinations, Core sockets, credential rediscovery, and writes outside
scratch/private spool. This protects trusted native Python from accidental
actions; no claim of an OS sandbox for arbitrary hostile Python.

## Verification and acceptance boundary

Run `python -B -m unittest discover -s tests -p test_scenario_probe.py -v` with
`PYTHONPATH=.:core` and the Hermes runtime. To exercise actual installed Hermes
offline, explicitly set `SCENARIO_HERMES_SOURCE=/opt/hermes-agent` and
`SCENARIO_HERMES_PYTHON=/opt/hermes-agent/venv/bin/python`. Native checks run the
real loop/list/view with **scripted fixture responses**, no API/network request.
They are consumer wiring/isolation evidence, not live model acceptance.

Local verification on 2026-09-30: 12 new tests passed, including all three native
offline scenarios using the supplied Hermes source and the installed Hermes
Python runtime; the four existing candidate-validation tests also passed.
Timeout usage replay was exercised through a disposable real Core Store's
`record_usage`, preserving unknown cost/tokens and idempotent replay. No model
API, SSH, production operation, Git command or delegation was performed here.

For live P6, main installs config bound to a real candidate, runs all three
scenarios using approved inference, records actual outcomes, and verifies usage
replay. Native target release discovery and owner-bound approval still run via
existing P6 code. This isolated probe does not establish full production gateway
behavior, natural-language generalization, business-tool success, or permission
to publish. The first school material is the user-selected four-page official
Japanese 秘書検定 PDF; do not call it a whole textbook or invent completed reading.

Rollback: remove the configured scenario command/config or restore the prior
wrapper. Validation then stays `unknown`. Preserve usage spool, learning records,
approvals, immutable skill versions and all existing target profiles.
