# Independent public-candidate export

Status: private engineering work; no publication authorized.

## Binding scope

Preserve the private full-history archive. Reuse the backend org_sync sanitizer, add a frontend policy, and prepare a new independent current-source candidate. Do not publish, change repository visibility, push original Git history, or rewrite private history. Public release requires an explicit later approval of the exact candidate and destination.

## Implementation

- [ ] Harden backend exporter path, template, bounded reads, and subscription-host checks with regression tests.
- [ ] Add frontend export rules: preserve runtime modules/contracts/prompts, move the runtime feature index out of construction documentation, neutralize private demo records and embedded avatar material.
- [ ] Add monorepo coordinator: fixed source identity and blob checks, source-only policy, exclusions, independent final scan, external review manifest, isolated fresh Git root.
- [ ] Audit first-party references, binary/media metadata, preserved third-party notices, dependency licenses and project-license gaps.
- [ ] Execute candidate export, relevant exporter tests and offline frontend/backend smoke. Report exact blockers and uncovered behaviors.
- [ ] Save engineering changes as a private draft PR. No merge or public release.

## Review focus

Missing or stale source files must fail closed. Excluded runtime dependencies must be detected by candidate smoke. Private source provenance must stay outside the public tree. Legal attributions must not be scrubbed. Fresh Git objects must have no borrowed store, no ancestors, no extra unreachable objects, and a neutral commit identity. Existing same-content public blobs may have the same object IDs as their source; that is not history reuse.

## Decisions

A new Git repository is created from reviewed output bytes. Rewriting or orphan-branching the old repository is rejected because it retains an avoidable private object/ref surface. Scan success is bounded automated evidence, not a full semantic privacy certification. Missing project licensing prevents publication but does not prevent private technical preparation.
