# U08 attempt 3 producer contract for I0 / U22 (early contract)

This additive contract is available for U22's independent terminal/tick work.
It does not claim scheduler integration, numerical policy acceptance or live.

Bili: restored `deploy/mimi-bili/bili_job.py:main` is the existing timer job.
Call `main(preferences=PreferencesClient(...), identity_provider=current_identity,
authorized=current_bili_grant, round_path=installed_absolute_bili_round_path)`.
`current_identity()` must return current authenticated `{principal, profile}`;
`current_bili_grant(principal, operation)` must read U07's current Bilibili binding
for `browse`, `collect`, `follow`, returning literal True only when permitted.
Host owns binding the principal to the account; no default principal. `main`
checks current preferences and grant before reading keywords or moving cursor.
Use `bili_job.py --host-factory installed_module:factory` for timer composition;
factory returns those exact keyword args. This is trusted host Python, not a
browser/model factory name. Host must pass actual sibling `bili_round.py`, never
the historical `/tmp/bili_round2.py`. Original comment/digest/report semantics
remain. No rating is inferred from digests or the author subscription list.

Rating producer seam: `rated_video(..., video={content_id:'bilibili:'+bvid,
bvid, aid, mid}, score=video_numeric_score_or_None, rating_id=stable_source_event_id,
threshold=video_threshold_or_None, author_score=author_numeric_score_or_None,
author_threshold=author_threshold_or_None, folder_id=authorized_folder,
authorized=current_bili_grant)`. `SourceRating` / `RatingPolicy` validate finite
numeric values, reject bool/vote values. Video and author inputs are separate;
missing rules return `rating_policy_pending`, missing scores `rating_source_pending`.
Both actual policy thresholds are pending user decision. No default threshold.
Native `view` response must bind the exact bvid, aid and uploader MID before
writes. Core keys remain event_id + ':' + provider/native content identity,
separately per collect/follow. Replays retain existing reservations/unknowns.

Proactive: additive `deploy/hermes/ui26_proactive_hook.py:ProactiveJobHook.run`
is the before-execution wrapper for host-designated native proactive jobs.
U22 invokes it IN PLACE OF the existing native proactive producer once, never
after an already delivered terminal result. Ordinary jobs bypass it unchanged.
No new timer, loop, session HTTP sender or scheduler is added. Host bindings
allowlist the actual native job ID to a current identity provider. Native job/run
IDs are required, stable across replay and distinct between genuine runs.
`run(job_id=..., run_id=..., session_id=..., prompt=..., execute=...)` invokes
`execute()` only after Core quota/preferences and current scope permit it.
The callback is the existing native generation/delivery path, preserving that
job's model, tools, skills and delivery semantics. It returns `NativeSuggestion`
with the actual effective session ID, nonempty generated content, and native
receipt. It must raise on failure/uncertain delivery; unknown retains its slot.
Do not synthesize receipt text from terminal status. U22 owns deriving native
run IDs and mapping the real callback result; if unavailable, leave this binding
uninstalled and report that exact integration gap. See hook docstrings/tests.
Do not invoke both callback AND Session API for the same proposal.

I0 keeps its existing migration/owner-only Core registrations from
`I0-registration.md`. U22 retains native lifecycle/terminal/tick ownership;
U08 only supplies the owned job and additive preference wrapper. Combined actual
native execution plus Core and independent Luna/final real candidate are separate
required gates. C0 executes cross-machine checks; no worker SSH or live send.

## Exact pinned native cron call adapter

U22's local fixed native source is now available at
`../U22/tests/features/routines_guard/repair3/native/cron/scheduler.py`
(source manifest fixes Hermes c07501ec411b5364e5b12b7258c25a6a4c758545).
At `_run_one_job_body`, the native invocation is
`success, output, final_response, error = run_job(job, **_run_kwargs)` (line 3197
in that source). U08 provides the concrete adapter:

```python
wrapped = proactive_hook.run_native_job(
    job, scheduler=cron_scheduler_module,
    target_session_id=trusted_host_bound_delivery_session,
    **_run_kwargs,
)
if wrapped['native_result'] is not None:
    success, output, final_response, error = wrapped['native_result']
else:
    # U22 installs its native explicit policy-skip terminal branch here.
    # Do not fabricate (True, '', '', None), call run_job again, or deliver replay.
    record_native_policy_skip(wrapped['decision'])
```

`record_native_policy_skip` above is an integration requirement, not an existing
endpoint/function claim. U22 owns implementing it with the actual native durable
execution bookkeeping and must exit the body before output/delivery on this
branch. U08 does not edit that shared/native body. Keep the original finally and
agent teardown path intact. Unbound ordinary jobs call `run_job` directly.

The adapter enforces stable `job['execution_id']`, passes original job/model/
skills plus `_run_kwargs` (including deferred teardown) unchanged, and returns
the exact native tuple when invoked. Native cron's tuple contains no effective
session ID. Its receipt is distinctly `hermes.cron.suggestion` with native output,
job/execution IDs, response and host-bound target session; no fake Session API
receipt/session ID. Existing native delivery occurs afterwards in the original
body; this receipt proves generation only, not external delivery. Failures or
silent/empty results retain an unknown quota slot conservatively and return the
original tuple for native bookkeeping. Replay never executes or delivers again.
Full pinned scheduler lifecycle through this installation is U22/I0's next joint
gate; the local adapter boundary test alone does not prove it.

## Exact current U07 mapping and gap

`U07BiliGrant(connections_service, current_u07_identity, account_mid=actual_account_mid)`
is callable as the `authorized(principal, operation)` port. It calls the actual
`ConnectionService.read_binding(identity, 'bilibili', permission=...)`, mapping
`browse` to current `read`; it checks current full readiness, target account MID
and source object's account_id. It never reads cookies. U07 exceptions propagate
as a failed authorization check, not a success. U07's trusted identity profile is
a scope **string**; U08's preferences profile contains trusted **timezone**.
Host must resolve both from its real principal registry, not interchange them.

Current U07 `BilibiliSource.probe` advertises only `['read']`; collect/follow
capabilities are NOT supplied by that producer. The adapter requests explicit
`collect` / `follow`, which current U07 must deny until the owner provides actual
observed capability and current grant. No silent mapping of write actions to
`read`. This is a separate exact U07 integration gap alongside pending numerical
policy. C0/I0 must coordinate U07 capability/approval ownership before real writes.
