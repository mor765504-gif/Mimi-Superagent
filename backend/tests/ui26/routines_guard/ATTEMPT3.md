# U22 attempt3 backend handoff

Local focused checks PASS: 10 pinned native hook, 2 source capture, 18 existing
Core, 5 existing API and 3 frontend checks. Exact commands/exits, source byte
manifest, failures and I0 contract are in the lab's
`tests/features/routines_guard/repair3/REPORT.md`, `final-checks.json`,
`candidate-files.json`, `scoped.patch`, `I0-INTEGRATION.md`.

Fixed backend input 88936bd7168cabc2f154bfa63f002d2b483c3c94; fixed lab input
be2c5d1c7e0c628d138639efdc45340331979e9a. Runtime gpt-6.1-sol/high verified from
own dispatch log header. No Git command or upload; no independent Luna or final
candidate acceptance claimed. No shared migration or root changes.

C0 Linux-only unique unit check (not executed by U22):
`python3.11 .local/backend/tests/ui26/routines_guard/linux_disposable_timer.py`
from the lab checkout. Adjacent capture_disposable_timer.py is its ExecStart.
Both are syntax checked only for Linux, not presented as a real systemd result.

I0 installs hash-checked native patches using deploy.hermes.ui26_routines_hook
patch_native; configures an importable trusted factory in both gateway/worker,
the existing owner-only Core socket and a separate routine_producer selector;
binds actual canonical artifact roots, native jobs and dedicated systemd source
units. All exact signatures and deployment scope are in I0-INTEGRATION.md.
No second scheduler/database or Bili-as-Hermes mapping. Real model/managed
launcher/source/live identity composition and Luna/final real candidate remain.

Rollback scoped source changes/native patch replacements; preserve all existing
Core/source data and uncertain invocation reservations. No production invocation,
credentials, SSH or actual external send was used by this repair.
