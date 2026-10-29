# BR04 bounded Linux driver acceptance

This accepts the bounded driver/diagnostic changes only. Complete R-B04 resource comparison, warm-profile reuse, trusted cross-consumer host binding, real customer/Profile and production remain INCOMPLETE/NOT_RUN. Original D03 full goal, T0/deadline2026-10-29T16:44:45Z and AUTO_RESUMEfalse are unchanged.

## Fixed tested candidate

Inherited BR04 source4597691306b619c0ce050b728458ca2dab82f148 plus stages72/75/77 driver/test/README changes. Exact transferred source bundle: [archive](patches/BR04-LINUX-SOURCE-BUNDLE.tar.gz), [manifest](patches/BR04-LINUX-SOURCE-MANIFEST.json). Archive identity b6b1f35e10f850c53533a7531ff09e5417d6aa82ab9b5b00956f72e7bac0220a. Pinned BR01 engine1948773feb1ffa89f209cb5568bce69f41bda6eeb8927e9da36b8a3f5b2db05a is unchanged. The worktree driver bytes matched the tested archive before source commit. Subsequent documentation/merge commits do not replace this tested baseline.

C0 reviewed compact private paths, filesystem-byte socket preflight, bounded private traceback preserving fatal lines, descendant identity/profile probe and finite cleanup audit. Seven targeted path/private-root/diagnostic checks PASS exit0; previous five ancestry/profile/identity checks retain their stage75 baseline. Earlier13 benchmark/protocol checks remain inherited, not rerun without affected changes.

## Actual Linux results

Existing authorized Linux6.8.0-31 x86_64 host, Python3.12.3, Playwright1.55.0, Chrome156.0.8078.47; existing uid995 and dependencies. Browser sandbox retained. New private task directory only; no install, global network/ACL/profile/service/credential changes. Archive identity and target source manifest matched before execution.

Normal prescribed short layout: projected singleton path82 bytes within candidate99-byte threshold. Both planned phases actually passed launch, navigation/readiness, PNG, coordinate click, keyboard DOM check and close. Each live snapshot observed matching Chrome executable and user-data-dir inside its owned phase root, including Chrome's different process group/session, with no snapshot errors. Recorded post-close identities were absent. Driver exit1/statusINCOMPLETE is correct: finite ancestry/process snapshots cannot exclude unseen/reparented/short-lived or escaped processes.

Deep private-root negative: projected path176 bytes, driver exit2/statusNOT_RUN with explicit singleton socket budget reason and no executed phases. No browser probing was performed by that negative.

Earlier stage75 two deep-root launch failures and full Chrome `Socket path too long` diagnostic remain retained. SCP transport failure was recovered through existing SSH stdin, preserving the same archive. Same stage75 bytes passed browser actions and captured identities under a shorter private root; these observations were not relabelled as stage77 tests.

## Limits and rollback

Cold/warm are phase labels; both use fresh browser profiles, not demonstrated warm-profile reuse. Benchmark group-only/post-close CPU/RSS does not measure complete live browser usage, continuous peaks or a paired improvement. Workload is controlled synthetic local HTML with BR01 C-B fixture authority, not production identity. Browser flags do not prove egress isolation. MLRA-F corresponding baseline is still NOT_RUN, so no resource savings/minimum VM claim.

Raw execution/failed-attempt/identity/diagnostic evidence and task directories remain private outside Git; this archive contains source/fixture files only. Roll back the scoped driver/test/README changes to restore prior harness behavior; preserve earlier private runs and original profiles. Current-head required CI/normal PR integration are separate from the scoped local/target evidence here.

Post-main integration: fetched and normally merged actual origin/main70bd8570b15472abbcc2b9ab97d3005da308e8ba without conflicts. Tested merge baseline `6681dff7a21d9d56187487f62563d879c55df936`: `PYTHONPATH=evals/browser_runtime PYTHONDONTWRITEBYTECODE=1` with selected Python3.11.16 `-B -m unittest test_linux_consumer_driver -q`, 17 PASS, exit0, no skips. Source/target archive baseline above remains fixed; this report update does not replace it.
