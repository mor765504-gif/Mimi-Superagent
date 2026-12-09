# C0 subsequent independent review — gpt-6-luna high

Review U10 attempt5 read-only after original-owner implementation. Do not
delegate recursively or use native agents. No Git/SSH/credential access, real
provider, production/config/data changes, STATE edits or self-final acceptance.
Check STOP_REQUESTED at major steps. Use an existing runtime and isolated local
sockets only if replaying the focused local script.

Read `../U10-a5.md`, `../INTEGRATION-a5.md`, this attempt5 directory, selected
input manifest and final command/evidence receipts. Product backend/shared I0
code is unchanged; all new code is in own tests. Read only direct producer
context needed to assess a specific defect. Preserve previous failure logs.

Check account-first reservation/claim before request-time key, canonical ledger
required under lock, root/managed-owner refusal, no second quota capacity, exact
same attempt/task/reservation/usage mirroring, native `_files`/snapshot integrity,
UNKNOWN/no-refund/no-resend and old account entry preservation. Check the actual
BailianClient has no fake-provider construction/fallback; the runtime factory
uses existing binding reader/FreeOnlyTransport and one bounded sync ASR dispatch.
Check C0 API replay/reopen/readback and optional U01 browser contract faithfully
state their evidence levels and unrun gates. No broad matrix or root changes.

Local replay:

```sh
PYTHONDONTWRITEBYTECODE=1 /path/to/existing/python tests/features/asr/check_attempt5.py \
  --python /path/to/existing/python --output /new/review-evidence-directory
```

Report concrete trigger/consequence/file location for findings. Distinguish
source review, local fake transport proof, unrun real provider, I0 integration
and C0 final acceptance. Return independent PASS/FAIL with actual command/exits;
do not mark the package accepted. The worker has not launched this review.
