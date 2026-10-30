# Original finance PDF viewer candidate — I-U107

Source: `09db9a8a55e581d4c71059a736ce179a0367d440` on existing integration branch; base main `ceef20ba593ef069b0c17caf3ba9bdcbdf442df3`. This source delivery is separate from the running I-U109 public-material acceptance harness; no in-flight harness or private WIP was staged.

Finance material and answer citation actions can open a page of an original PDF using a server-owned UI capability. The server retains the Core handle, rechecks trusted principal/profile/customer/session/generation and bounds each range to 256 KiB. The browser verifies complete byte size and SHA-256 before opening the Blob URL at the cited page; selection/watch invalidation disposes it and discards late responses. Missing operations remain visibly unavailable. Table/row/column are metadata; table-cell visual highlighting is not implemented.

C0 independently ran:

- `python -B -m unittest discover -s tests/features/enterprise_finance/server -p 'test_*.py' -q`: 32 executions PASS, exit 0, including inherited repeated cases.
- `node --test tests/features/enterprise_finance/original_viewer.test.mjs tests/enterprise_mount.test.mjs tests/features/enterprise_mount.test.mjs tests/features/enterprise_finance/browser/test_answers.mjs tests/features/enterprise_finance/browser/test_materials.mjs`: 58 PASS, zero skips, exit 0.
- The staged diff, including both new test files, passed `git diff --cached --check` before source commit.

These checks use controlled host ports. Worker107 additionally exercised the normal root/App/HTTP and isolated real Chrome with a generated two-page synthetic PDF; that result is fixture evidence, not C0 independent native/Core acceptance.

Actual downloaded IBM public financial PDF → separate Core → normal UI HTTP → Chrome is running as I-U109 against frozen backend106. Backend106's independent source review found three concrete expiry defects; C0 reproduced late-read and unrelated-grant triggers. Original I-B110 is preparing a private correction, without changing 109's frozen source. Consequently actual public-pair acceptance remains pending and the old controlled passes do not override those failures.

The installed backend payload's complete enterprise import closure, real native/OS identity, actual customer/provider approval, user visual acceptance, deployment and full D03 acceptance remain unverified. No workflow, branch protection, account, credentials, production or prior acceptance record changed. Raw PDF/profile/database/screenshots stay out of Git.
