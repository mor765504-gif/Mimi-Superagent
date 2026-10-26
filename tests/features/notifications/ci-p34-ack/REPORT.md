# U12 bounded P34 ACK fixture repair

**Local affected verification PASS:** original two errors reproduced; exact owner
ACK overlay gives **20/20 G2 tests PASS** plus **4/4 strict ACK boundary tests PASS**.
All runs have zero skips. Original attempt21 required-suite result remains FAIL.
No full-suite or whole-vNext rerun was performed.

## Fixed inputs and owned delta

| Input | Exact commit |
| --- | --- |
| Current combined UI | `0c7fcbe05e6fb4e14ee777009762355f338faf02` |
| Current combined backend | `69edf9acf227a06d71524c08fd9bda4fc797f785` |
| Source merge baseline UI | `9f2cf3c557120845dfb63f5417c866c744c520a3` |
| Source merge baseline backend | `6f143bb16ac6865a4e261a20edd49982d9d282e2` |
| U12 UI owner head | `b9990610c231ab294c2204c7a5ada87bcf363630` |
| U12 backend owner head | `059ed3494f6c655e0214fa5da61623f594d7fa7c` |

Only backend overlay path:
`adapters/p34_host/tests/test_g2_identity_boundary.py`.
The supplied owner worktree already contains the precise **uncommitted** fixture
repair; its `059ed349…` committed file still equals the combined baseline. This
worker reused the working bytes without a redundant source edit. Its diff against
the fixed combined input is [backend.patch](backend.patch):

- Return synthetic `{'errcode':0, 'headers':{'req_id':'FIXTURE-ONLY-G2-ACK'}}`
  from the fake media adapter, following the accepted U12a5 ACK pattern.
- Extend the exact receipt-field set with `remote_receipt_id` and assert that
  its value equals the fixture request ID.

Combined baseline file SHA-256:
`217437328bcecd4f2ff85ecaac7a7971b227edb4364bebfbe572d6117654e3b9`.
Overlay file SHA-256:
`5b87fbd54c4af37eae86c473e683503563705017c9d4dc4f858a0db9a57fcefb`.
Source patch SHA-256:
`524a036cb0a2c80442a15fc221698859d3cce1ed831b9ae3076449cccb5763af`.

The private backend snapshot was extracted from read-only
`git -C /Users/run176504/Documents/Codex/ui26/I0/.local/backend archive 69edf9acf227a06d71524c08fd9bda4fc797f785`
(exit 0), then overlaid with only that file. Snapshot inventories confirm zero
changed paths for red and exactly that one changed path for green/boundaries.
The actual combined consumer, Core and shared migration helper execute from this
snapshot. Their hashes match `git show 69edf9:…`; the stale owner-branch helper
was never copied. [inputs.json](inputs.json) records those hashes.

Original identity/auth checks, independent Core-owner/WeCom-owner/channel values,
receipt binding mismatch checks, unknown-before-ACK, real ebook pipeline and
outbox reconciliation, duplicate/restart/no-resend assertions remain unchanged.
The existing schema-18 compatibility fixture is unchanged; no new schema pin or
downgrade was introduced. The consumer alone generates the successful receipt
and reconciliation writes the business status. Existing deliberate receipt
tampering remains solely for channel/source/key rejection assertions.

## Exact execution and preserved failures

From `/Users/run176504/Documents/Codex/ui26/U12`:

```sh
/private/tmp/ui26-i0-a5-runtime/bin/python -B tests/features/notifications/ci-p34-ack/repro.py prepare
/private/tmp/ui26-i0-a5-runtime/bin/python -B tests/features/notifications/ci-p34-ack/repro.py red
/private/tmp/ui26-i0-a5-runtime/bin/python -B tests/features/notifications/ci-p34-ack/repro.py green
/private/tmp/ui26-i0-a5-runtime/bin/python -B tests/features/notifications/ci-p34-ack/repro.py boundaries
git -C .local/backend diff --check -- adapters/p34_host/tests/test_g2_identity_boundary.py
```

| Run | Exit | Actual result / evidence |
| --- | --- | --- |
| prepare, first attempt | 1 | Python's data extraction filter rejected the tracked absolute deployment symlink `vps/opt-assisthub/intelligence-production/current`; no test ran. |
| prepare, corrected extraction | 0 | Preserve tracked symlinks as inert links; validate extraction parents stay inside snapshot. No link target is followed by extraction/inventory. |
| red, unchanged `69edf9` | 1 | Both named cases ERROR with FileNotFoundError for missing `sent/*.receipt.json`; [red.json](red.json). |
| green, entire G2 module | 0 | 20 run, 0 failures/errors/skips; [green.json](green.json). |
| boundaries, four selected tests | 0 | 4 run, 0 failures/errors/skips; [boundaries.json](boundaries.json). |
| scoped diff whitespace check | 0 | PASS. |
| extra owner-commit provenance assertion | 1 | An initial assumption that the overlay was committed proved false; read-only diff/show confirmed it is the pre-existing uncommitted owner delta. Corrected provenance is recorded here and in inputs.json; test results are unaffected. |

Red selects exactly
`test_schema18_real_ebook_pipeline_outbox_reconcile_and_no_resend` and
`test_wecom_turn_enqueues_owner_and_receipt_translates_only_after_matching_channel`.
Green loads the entire `adapters.p34_host.tests.test_g2_identity_boundary` module.
Boundary selections are the unchanged actual consumer tests for ambiguous ACKs
(including bare `errcode:0`) remaining unknown without retries after reconstruction,
explicit negative ACK retry exhaustion, durable deduplication across restart, and
send exceptions remaining unknown with one attempt and no secret in the receipt.

Each linked run JSON records the exact child argv, cwd, full allowlisted environment,
exit, counts and raw-log path/hash. The supervisor propagates the child exit.
The reused attempt21 environment recipe has a new private HOME/TMPDIR, snapshot
PYTHONPATH, all three UI roots pointing read-only to I0, telemetry disabled,
`PIP_NO_INDEX=1`, `npm_config_update_notifier=false`, `npm_config_offline=true`.
No ambient provider/credential environment is inherited. No npm command is needed.
Network connect and DNS are guarded before test import. Observed host is macOS
15.3.1 arm64, Python 3.11.16; no Linux result is inferred.

Original attempt21 evidence remains untouched in I0:
`tests/features/i0_ci_closure/i0-attempt21-logs/required.log:3317–3349`
and `environment-affected-required.log:253–285`.
[original-failures.json](original-failures.json) preserves original exact commands,
environment, exit 1, baseline report reference/hash and verified raw-log digests.
Required log SHA-256:
`c3cea15bd2f3e8b3403ee9bc4f7cb70f269be3d9a324e4f2ecd57ab2e660e680`;
follow-up log SHA-256:
`e57ddedbb7a5b7ed89aa24198f5919d0dcc205cd1afe41a98996a20986c03bf2`.
New raw logs, snapshots/archive and temporary synthetic databases stay under
`/private/tmp/ui26-u12-ci-p34-ack-jsit4c4m`; none is a deliverable.

## C0 collection and remaining scope

Collect this report, source patch, replay script and sanitized JSON evidence only.
Do not collect node_modules, private copies, raw logs or databases. The owned test
is an uncommitted delta on backend owner head `059ed349…`; C0 should collect this
one-file change against the fixed combined input. Rollback is omission/reversal
of exactly the two ACK-fixture hunks by C0.

STOP_REQUESTED was absent at start, test boundaries and final verification. No
I0 working files, STATE, receipts, production code or subscription fixtures were
edited. No Git mutations, GitHub access, CI polling/reruns, SSH/provider operations,
real sends, production actions or agents were used. Local read-only Git commands
were used only for the requested fixed inputs and scoped inspection.

The bounded owned failures are resolved locally. C0 owns scoped commits, normal
integration, the later concentrated Luna review and cross-machine/Linux/live
acceptance. The independent subscription follow-up and global required closure
are outside this repair; their status is not upgraded by these local results.
