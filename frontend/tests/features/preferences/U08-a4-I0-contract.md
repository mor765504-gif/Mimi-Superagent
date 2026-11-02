# U08 attempt 4 frozen construction contract

Baseline inputs supplied by C0: own lab `527e72aac947397d0f7ed2f978d91bd41cc9858b`, backend `d84b82efc6b71e23e2ee31a903d1692e731d5bb4`; I0 read-only UI `1e9e47f43be13a103df52e544c2fa810c91683f7`, backend `9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146`. Native `c07501ec411b5364e5b12b7258c25a6a4c758545` at I0/.local/i0-attempt6/native-original. No Git operations by worker.

Goal: actual Mimi native analysis produces a strictly validated versioned video/author rating, consumed by the existing BiliPreferencesConsumer.rated. Scores use 0–10 as an interface scale, never as an action threshold. No recommendation system, scheduler, database, agent authority, model/provider change, production setup or real external action.

Build DAG: frozen source/result contract -> native AIAgent empty-tool adapter + existing Core effect reservation -> source consumer -> existing rated effects. Acceptance DAG: strict parser negatives + persisted replay -> actual native implementation with loopback HTTP model fixture -> real BiliAPI with isolated protocol transport -> independent Luna High -> original-owner fixes -> I0 normal integration -> C0 authorized synthetic native run. Fixture output is not actual model scoring evidence.

Write ownership: new deploy/hermes/ui26_rating.py and deploy/mimi-bili/ui26_scoring.py; existing core/assisthub_core/preferences.py, deploy/mimi-bili/{bili_job.py,ui26_preferences.py}, tests/ui26/preferences/**; own lab tests/features/preferences/**. No common host/native/schema registration, root, auth, STATE, migration or global configuration edits. I0 owns shared wiring.

Source event entry: MimiBiliScoring.consume(source), called by the current trusted capture host when a video transcript/content is available (not from U24 votes or digest metadata). source has exact keys source_event_id, video, content, author_evidence; video is existing canonical {content_id,bvid,aid,mid}; content and author_evidence are arrays of {ref,text}. Refs are unique across both arrays and quotes must match actual captured text. Empty content is rejected. Host identity_provider returns current authenticated principal, profile (timezone), profile_id and allowed_sessions; interests_provider(identity) returns actual current trusted interests as a nonempty list of strings. Native adapter is bound to an allowed host analysis session. Same event/content key is stable; principal, profile, content and interests hashes are immutable reservation payload, never a changed retry key.

Result: exact schema mimi.bili.rating.v1, source binding, separate video and author objects {score,reason,evidence:[{ref,quote}]}. score is finite 0–10 or null; known scores require exact source quotes. Author evidence must come from author_evidence, never copied from video grade or subscription/vote conversion. No author evidence => null and no follow. Unknown reasons remain explicit. Extra fields/actions, duplicate JSON keys, NaN, wrong identity/hash and unbound references are rejected before any Bili action.

Persistence: additive mimi_rating consumer in existing Core preferences effect table, through the existing owner-only PreferencesClient begin_effect/finish_effect port. No schema change, no proactive slot. Reserve before native call; succeeded receipt caches parsed rating plus actual native receipt. Pending/unknown/failed never redispatch automatically. Changed payload on same key conflicts. Native receipt records actual AIAgent session/turn and final output available; absent run/message IDs are not invented.

Native boundary: use pinned run_agent.AIAgent(enabled_toolsets=[], disabled_toolsets=all native toolsets, skip_memory=True, skip_context_files=True, skip_background_review=True), checking actual tools and valid_tool_names before/after invocation. This is the existing native tool selection implementation, not a new API JSON field or prompt-only policy. Host factory reuses gateway runtime resolution and api_host._select_agent_runtime plus native session DB; no Session chat POST for scoring. Same selected profile/model/provider retained, no fallback substitution. External text is encoded as data with trusted scoring instructions separate. Existing completed structured rating is replayed; no second grading call.

I0 wiring: construct HermesRatingAnalysis.from_api_host(api_host, session_id=trusted_analysis_session, gateway_session_key=trusted_key, session_model=current_session_model, confirmed_runtime_lock=current_lock); construct MimiBiliScoring with current Core PreferencesClient, BiliAPI and current U07 grant, current identity/interests providers. Call consume once at actual captured-source terminal event. For owned timer integration, bili_job.main accepts scoring + captured_sources host port and invokes the same source consumer after the actual round, before report. captured_sources reads the existing durable source artifacts and yields exact source records; it must not synthesize IDs/content or use digest summaries as transcripts. I0 must bind capture artifacts at the shared native source host; U08 does not claim that installation exists. This event hook also works independently of the browsing timer and does not start a new timer.

Trusted setup kwargs: threshold (video), author_threshold independently in [0,10] or None; folder_id positive native authorized favorite folder or None; authorized is current U07BiliGrant. None means needs_configuration/no action for that operation; no production defaults. Current U07 read-only binding still denies collect/follow. Existing three UI/Core defaults stay unchanged. Current preferences version and grants are rechecked before each API action. Legacy comment path is removed from automatic main; no hidden retired comment execution.

Acceptance: actual Core config, typed source/parser, empty-tool native implementation loopback fixture, BiliAPI isolated protocol fake; source/hash/profile conflicts, unknown/malformed/author-unknown, independent thresholds, on/off/version, grant revocation, completed replay, uncertain no resend and no proactive quota. Runnable bounded C0 command/report added after implementation.

Rollback: scoped revert of these owned source/tests and I0 hook removal; preserve all original evidence/failures, Core effects, uncertain reservations, job artifacts and counters. Never delete/rekey uncertain outcomes.


## Implemented signatures and I0 installation details

```python
analysis = HermesRatingAnalysis.from_api_host(
    api_host, session_id=trusted_analysis_session,
    gateway_session_key=current_gateway_key,
    session_model=current_session_model,
    confirmed_runtime_lock=current_confirmed_lock)
scoring = MimiBiliScoring(
    preferences_client, bili_api, analysis,
    identity_provider=current_identity,
    interests_provider=current_trusted_interests,
    authorized=current_u07_bili_grant,
    threshold=trusted_video_threshold_or_None,
    author_threshold=trusted_author_threshold_or_None,
    folder_id=trusted_favorite_folder_or_None)
# At existing captured-source terminal host event:
result = scoring.consume(captured_source, expected_identity=current_identity())
# Existing timer alternative (not an additional producer):
bili_job.main(preferences=preferences_client,
    identity_provider=current_identity, authorized=current_u07_bili_grant,
    round_path=installed_round_path, scoring=scoring,
    captured_sources=read_current_round_captured_artifacts)
```

Names prefixed current/trusted/installed/read above designate required existing
host bindings, not new endpoint claims. U08's actual native adapter is implemented;
I0 owns admitting it under the current profile context and existing session/run
lifecycle/concurrency guard. Never install both terminal and timer invocations for
one source as two independent native analyses; stable event reservations still
suppress replay. Keep the original capture host event ID across retries/restarts.
The same event changed content/interests/profile is a conflict, not a new retry.
No fallback runtime is substituted: native resolver fallback notice is rejected.
Current model is read from native SessionDB then passed through native
_select_agent_runtime. Existing API host must supply working native persistence.
Actual native turn_id and terminal message_row_ids (when available in SessionDB)
are recorded; no API-server run_id/message UUID is manufactured.

`consume` returns `analysis_status='succeeded'` only for a validated completed or
cached analysis; `status='needs_configuration'` if either action lacks thresholds
or the favorite folder, otherwise `status='rated'`. Each effect has its own
allowed/reason/status/version. A completed analysis does not claim a Bili action.
Core consumer name is `mimi_rating`; begin_effect/finish_effect use existing IPC
args unchanged. Current I0 has preferences tables registered in schema_v24.sql;
U08 changes no migration or registration. Apply the owned preferences.py delta
through normal integration; do not manually execute schema fragments on RC.
Local disposable tests alone install the pre-existing fragment.

No installed bili_round/capture artifact reader exists in this own sparse input.
U08 therefore implements the native producer and actual job consumption, while
I0 binds exact real capture records at the shared host. Do not reconstruct missing
transcripts or native aid/MID from digest labels; missing capture facts must fail.
U07 still needs explicit observed collect/follow capabilities/current grants;
read alone never permits writes. Threshold setup can remain later without
blocking producer integration; it always results in no unconfigured action.

Bounded local replay (synthetic HTTP model output, never vendor inference):

```sh
PYTHONDONTWRITEBYTECODE=1 /private/tmp/ui26-i0-a5-runtime/bin/python tests/features/preferences/run_attempt4.py
```

C0's later actual-Mimi probe, after I0 integrates registered Core and supplies a
trusted installed `module:function` returning the actual `HermesRatingAnalysis`
from the factory above, bound to an admitted synthetic analysis session:

```sh
PYTHONDONTWRITEBYTECODE=1 /private/tmp/ui26-i0-a5-runtime/bin/python \
  tests/features/preferences/c0_actual_mimi_probe.py \
  --backend-root /path/to/final-integrated-backend \
  --native-root /path/to/pinned-native \
  --host-factory installed_host_module:u08_c0_analysis \
  --artifact-dir /private/tmp/u08-c0-actual-mimi-unique-attempt
```

The command always injects BiliAPI's isolated protocol opener with synthetic
cookie/CSRF; it never opens CookieStore or sends Bili HTTP. It uses synthetic
source/interests, synthetic thresholds 0 solely for fake effect verification,
and a separate persistent synthetic Core under artifact-dir. It never assigns a
score: the actual native model must return the structured rating. Unknown video
may produce no fake effect and remains explicit. Repeat with the SAME artifact-dir
and host session after uncertainty; do not replace keys/directories to resend.
Real native raw result/session IDs stay in that private C0 artifact, outside Git.
This command was exercised locally through `probe` with the loopback fixture;
its actual-model/final-migration CLI invocation is NOT_RUN here.
