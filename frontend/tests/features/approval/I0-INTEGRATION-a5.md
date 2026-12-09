U11 attempt5 — focused native approval timing repair; additive to a4.

1. Collect the repaired companion file from
   `.local/backend/tests/ui26/approval/test_native_call_path.py` into backend
   `tests/ui26/approval/test_native_call_path.py`. Collect the lab's new a5
   test/runner/evidence/report files and updated `approval.test.mjs` only within
   `tests/features/approval/`. No product code or schema change is required by a5.
   All original 16 native test method bodies and `command_for` remain unchanged.
2. Retain a4 Session/card implementation and its original I0 integration contract.
   Runtime patch SHA256 is
   `1f550edc35fa72705a0170f8ff2ae9eb481de92a18cb6b2b182d1975fc09450c`;
   frontend SHA256 is
   `9b165f2914853c4846f5e283538e2dc1c5b85bf3fd22bdeedf3a85a6b54bb5d6`.
   They were unchanged throughout a5. Do not replace them with an a3-only source.
3. Keep the actual I0 authority composition: native bridge and browser approval
   service must share `services['approval']`, the original Core Store and the
   trusted original run/session identity. I0 remains owner of root composition,
   middleware and migration registration. No version-fence or schema relaxation.
4. The existing I0 `tests/integration/ui26/native_checks.py` relocation still
   matches the repaired driver. The focused runner invokes that verifier
   unchanged, with only named-test selection and deterministic scheduling added
   through unittest's loader. It retains I0's actual `compose()` authority path.
   The local disposable-source smoke exercised this branch successfully; its
   sources/hashes are recorded, but it is not a fixed Linux candidate result.
5. Native inputs must be a pristine hierarchical c075 source copy containing the
   fourteen leaves listed in `verify-a5.py:SOURCE_NAMES`. The runner hashes them,
   patches only test-owned temporary copies and checks unchanged source inputs.
   `--lab` must be the same fixed candidate root that owns the I0 verifier;
   `--backend` must be that candidate's `.local/backend`. It imports no sibling
   owner worktree in I0 mode. Do not point this command at installed Hermes.

C0 Linux rerun, from a fixed candidate whose source paths are supplied explicitly:

```sh
TASK_PYTHON=/path/to/python3.12
TASK_LAB=/path/to/fixed/lab
TASK_NATIVE=/path/to/pristine/native-c075
TASK_OUTPUT=/path/to/new/u11-a5-focused-output
PYTHONDONTWRITEBYTECODE=1 "$TASK_PYTHON" "$TASK_LAB/tests/features/approval/verify-a5.py" \
  --lab "$TASK_LAB" --backend "$TASK_LAB/.local/backend" \
  --native "$TASK_NATIVE" \
  --integration-verifier "$TASK_LAB/tests/integration/ui26/native_checks.py" \
  --output "$TASK_OUTPUT" \
  --case test_actual_native_approve_once_receipt_and_compensation \
  --case test_actual_native_irreversible_preserves_original_result \
  --case test_native_enrollment_deadline_update_rejects_stale_then_fresh_decision
```

The output directory MUST NOT already exist. Each invocation writes `checks.txt`,
`receipt.json` and I0's relocated source under its new output directory. Preserve
the a6 Linux failures and earlier a4 reports unchanged. The default schedule forces
Core read v1 -> actual native deadline save v2 -> decision; the repaired setup
re-reads the stable pending state before deciding. `--schedule natural` runs the
two original tests without this external scheduling barrier. The new boundary
test always owns its own barrier and requires the stale request to fail with 409.
Optional `--repeat` repeats only the explicitly selected tests; no other-tool
matrix is added. Exit 0 requires every selected assertion and unchanged inputs.

Then run `node --test "$TASK_LAB/tests/features/approval/approval.test.mjs"` in
that lab with a fresh captured log. The added UI check has fixed authority
responses and proves the actual controller refresh/re-click contract only.

C0 must collect exact new heads and schedule subsequent independent
`gpt-6-luna high` against those heads and this evidence. This worker does not
recursively dispatch, edit STATE, SSH, publish, merge or self-accept. The final
Linux combined candidate/IPC/UI gate remains C0/I0's responsibility.

Rollback: scoped revert of a5's test-driver and test artifacts. Retain a4 product
repairs, approval data, receipts, previous evidence and migration history. No
data reset, production operation or installed-source modification is involved.
