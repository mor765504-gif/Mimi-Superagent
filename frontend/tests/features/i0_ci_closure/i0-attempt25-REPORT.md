# I0 attempt25 — approved private UI checkout configuration

Local configuration checks **PASS**. Applied exactly the approved one-line patch; no source or self-RC acceptance is claimed. Ready for C0 scoped collection, independent review and publication.

## Fixed inputs and scope

- UI HEAD: `a1b22ff1c3259025655a3d2a81b9c557c5c62685`.
- Backend HEAD: `22e61dc4127883f0217c0532ef848cbd6bae8b5d`.
- Approval: “允许，配置只读密钥并继续”, narrowed here to the workflow edit and local verification. C0 owns deploy-key/Actions Secret configuration and verification.
- Proposal: `../control/work/ui26/evidence/ci-private-ui-read-key.md`; exact patch: adjacent `ci-private-ui-read-key.patch`.
- Changed paths: `.local/backend/.github/workflows/convergence-tests.yml` and this report only. Existing untracked evidence and both backend dependency links were preserved. Both HEADs remain unchanged.

## Actual checks

Commands ran from I0; all entries below exited **0**.

| Command | Observed result |
|---|---|
| `git rev-parse HEAD`; `git -C .local/backend rev-parse HEAD`; both `git status --short` | Exact fixed inputs; no starting tracked changes |
| `patch --dry-run --batch --fuzz=0 -p1 -d .local/backend -i ../../../control/work/ui26/evidence/ci-private-ui-read-key.patch` | Approved proposal applies without offset/fuzz |
| `patch --batch --fuzz=0 -p1 -d .local/backend -i ../../../control/work/ui26/evidence/ci-private-ui-read-key.patch` | Applied approved patch |
| `python3 -B -` (inline verifier; PyYAML 6.0.3) | Assertions below PASS |
| `git -C .local/backend diff --check`; `git diff --check` (one invocation each) | No whitespace errors |

The inline verifier compared the workflow against `git show 22e61dc4127883f0217c0532ef848cbd6bae8b5d:.github/workflows/convergence-tests.yml`. Its generated unified diff exactly equals the approved patch. Removing the single added literal line restores the original bytes. Both versions were parsed with a SafeLoader subclass preserving GitHub's `on` key as text; removing only the new parsed `ssh-key` field restores the entire parsed baseline.

Assertions confirmed jobs `required`/`engineering`, `contents: read`, triggers, runners/matrices, checkout action and exact UI repository/ref, existing host-verification configuration, `persist-credentials: false`, paired roots and required test commands remain unchanged. Only `jobs.required.steps[1]` receives `ssh-key`; its value is exactly the expression `${{ secrets.UI26_CI_READ_KEY }}`, with no credential value introduced. Backend tracked diff contains only this workflow; UI tracked diff is empty.

STOP_REQUESTED was absent before reading inputs, before patching, during verification and at final scope inspection. No credentials, secret values, SSH files or external services were inspected. No Git mutation, GitHub/network operation, CI rerun, delegation, Superpowers, STATE edit or product/test/lock change occurred.

## Exact workflow diff

```diff
--- a/.github/workflows/convergence-tests.yml
+++ b/.github/workflows/convergence-tests.yml
@@ -44,6 +44,7 @@
           repository: mor765504-gif/mimi-ui-integration-lab
           ref: 1e9e47f43be13a103df52e544c2fa810c91683f7
           path: .local/ui26-ci
+          ssh-key: ${{ secrets.UI26_CI_READ_KEY }}
           persist-credentials: false
       - name: Pair UI26 tests with this backend checkout
         run: |
```

## Preserved evidence and remaining work

C0's existing local `../control/work/ui26/STATE.json`, `ci_infrastructure.current_fixed_candidate`, records backend `22e61dc…`: installed-student PASS (run `40371930692`), public-extract Linux/macOS PASS (run `40371930673`), and engineering Linux/macOS PASS (convergence run `40371930697`): **five prior passing checks**, preserved as historical evidence, not rerun or remotely reverified here.

Required job `121744640363` retains its failed prerequisite checkout (three attempts, `Repository not found`); downstream tests remain **NOT_RUN**, not product-test FAIL or PASS. Product suites were not rerun for this one-line configuration change. Authenticated fetch of fixed UI SHA `1e9e47f43be13a103df52e544c2fa810c91683f7` and actual CI remain C0 responsibilities. No authenticated fetch, remote CI, Linux, RC or production acceptance follows from these local checks. Rollback is removal of this one workflow line by C0; no credential operation was performed here.


## C0 authorized access verification

The user explicitly approved the dedicated read-only key and Actions Secret. GitHub deploy key ID `167750405` is attached to `mor765504-gif/mimi-ui-integration-lab` with `read_only=true`; backend Actions Secret `UI26_CI_READ_KEY` is present. C0 verified an authenticated SSH fetch of exact UI commit `1e9e47f43be13a103df52e544c2fa810c91683f7` on port 22 using only this key and GitHub-authenticated host-key metadata. The private key was uploaded through stdin and all owned local temporary key material was removed. No key value entered source, argv or logs.

GitHub normalizes away the public key's display comment; an initial full-string comparison was corrected to compare its algorithm and cryptographic key bytes. The same key and secret were retained, with no rotation or repeated creation. Actual CI must still confirm the workflow consumes the configured secret successfully. Repository visibility, existing credentials and branch protections were unchanged.
