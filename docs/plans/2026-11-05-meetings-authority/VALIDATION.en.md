# Meeting text-domain authority and recovery: acceptance

2026-11-05. Product db794bb6d18de1365b842dbf994ff8f1590223b3, stacked on PR9/72f846a. No merge, deployment or repository publication. [中文](VALIDATION.md)

Six public meeting operations and background asr_archive_commit require current enterprise_meetings operation grants, intersecting existing transcript/action/material/processing/human-approval policy. Existing Core/Store/fences/native adapters are reused. Reads are admitted before protected work and writes recheck at the original fence. An accepted confirmation is not relabeled unaccepted by a generic post-commit check.

The UI separates configured from authorized. Minutes generation survives view exit; display/read/watch/player resources retire, while confirmation's IndexedDB lease lasts until receipt persistence settles. Receipt-only recovery does not regenerate or automatically resubmit. New intent namespaces include profile; legacy records are preserved without automatic attribution. New status strings support Chinese and English.

Scoped results:97 backend paths and12 finite-install checks;76 frontend checks and two projection checks;11 independently repeated focused checks; actual Core/App/Chrome transcript→minutes→explicit confirmation→task/receipt journey;31/31 current PORT336 crossprocess ASR checks, zero skips. Groups overlap and are not summed.

Browser readback has one task/intent/durable minutes record, independent receipt-only recovery, no duplicate confirmation and zero final IDB/watch resources. ASR uses one actual Core+Broker owner, a separate MM process and the real FD guard, preserving process death/restart/lost-response/single-POST/replay assertions and current-permission negatives. The old unsupported fixture's13/27 failures remain recorded. ASR and browser evidence are distinct, not a claimed live audio-to-production-browser journey.

All25 package files are identical before/after parent synchronization (3acf8a04→db794bb6); the complete existing superagent check was then rerun, exit0, all eight mandatory stages plus collection passing. Seven-module home, overview/assets and earlier motion remain preserved.

Reproduce through tools/superagent.py check with the declared isolated Python and Chrome. The existing CI script entry includes the meeting proof; workflows are unchanged. Local evidence remains under .local/mcp-meetings-* and meetings-asr-port336-acceptance.log.

Core business state/policy/writes are actual; generator/model/provider/native transport collaborators are synthetic where stated. Production, real providers, cross-UID isolation, realtime speech and the absent production meeting_audio host remain unaccepted. No schema migration/new auth DB/MCP service was added. Rollback retains accepted jobs, archives, intents, receipts and history; production activation needs a separate concrete approved plan.
