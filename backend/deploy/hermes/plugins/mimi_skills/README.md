# Mimi managed skills

ProductRuntime mounts the existing P6 release factory in its one Core Store. The
native profile plugin overrides only `skills_list` and `skill_view`, with explicit
`plugins.entries.mimi_skills.allow_tool_override: true`. It never enables the
default ingress adapter, adds an approval API, or enables `skill_manage`.

Every managed read checks current profile/head/source authority before and after
reading, exact immutable artifact hashes, and the source actually selected by
Hermes. Pending, unknown, absent, withdrawn and source-invalid releases cannot
return content. Managed instructions are served without native preprocessing.
Reference bodies are unavailable because P6 currently approves only SKILL.md.

All names known to P6 are reserved across the two product profiles, even before
publication and after withdrawal. A same-name native copy or alias cannot act as
another approval authority. Other native skills retain their original loading,
readiness, preprocessing and repeat-view behavior. An already enabled native
`skill_manage` may still manage ordinary skills; its managed-name/path writes are
blocked by the native policy hook. This is not an OS sandbox against a separate
terminal or file writer running as the publisher UID. Existing execution
authorization remains authoritative; approved prose never grants tool rights.

Internal listing, write-guard and source checks use native path selection and
the current plugin registry without running readiness, secret capture or
credential registration. An allowed ordinary main-document load retains the
native setup flow; a reference read skips it as native Hermes does. Ordinary
preprocessing uses the verified captured text, retaining native banners, template
semantics (including legacy flat files), dedup and usage helpers. Internal raw
reads use an isolated native read-mark ContextVar; only the final returned target
can satisfy a background curator's read-before-write requirement. Existing caller
marks remain intact.

## Host configuration

The private, owned regular file `<state>/skills-release.json` must contain exactly:

```json
{
  "version": 1,
  "school_user": "the-existing-source-producer-os-user",
  "profiles": ["default", "ai-daily"],
  "tools": ["the-actual-configured-tool-name"],
  "scenario_command": ["/absolute/path/to/installed-scenario-probe"]
}
```

There are no placeholder defaults in production. `school_user` retains P6's
existing source-producer identity contract; it is not a product role or an
account created by Mimi. P6 requires that real, unprivileged UID to differ from
the publisher UID so the source producer cannot own/replace release paths. Using
the runtime UID would invalidate that boundary. The scenario executable must
pass P6's existing owner/permissions checks and return actual trigger/skip/stop
observations and evidence. Declared tools remain the host's allowlist, also
checked by the existing scenario and invocation boundaries.

Missing configuration is explicitly disabled; invalid configuration fails
startup. The host prepares empty per-profile views before native config caching
and uses real `HermesDiscovery`, `TrustedScenarioCommand`, `LearningRecords` and
`BoundConfirmations` with its existing turn verifier. The normal P6 authenticated
hash-bound approval/revoke protocol remains required. No additional confirmation
step is added by this plugin.

Release/source changes invalidate hot native list, dedup and prompt-index caches.
Direct native artifact probes remain intact because they must observe a pending
filesystem switch before Core can commit its head. Registered model-facing tools
always consult live Core state. Revocation cannot retract text already sent in
earlier conversation messages or undo earlier tool effects. Native prompt-index
metadata is a discovery hint; permission to load content comes from this adapter.
