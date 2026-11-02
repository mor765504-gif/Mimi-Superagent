# Documentation routing integration

The reusable classifier interface is `python3 ci_doc_route.py NAME_STATUS PATCH`.
Produce NAME_STATUS with `git diff --no-renames --name-status -z BASE HEAD` and
PATCH with `git diff --no-renames --unified=1000000 BASE HEAD`. Exit zero means
only existing, modified, narrowly scoped Markdown prose; any other exit means run
full checks. Obtain the classifier with `git show BASE:.github/scripts/ci_doc_route.py`,
not from the PR. A missing base helper, failed diff, or non-PR event must run full
checks. The first PR introducing the helper therefore runs full checks.

The three workflows retain their existing job names and runner protections. The
base helper validates simple inline local link targets in changed documents;
fragments are not checked as filenames or verified as heading IDs. Unsupported
Markdown link syntax routes full checks. Missing local targets fail lightweight
validation. External destinations are not fetched. GitHub-hosted execution and
required-check behavior still require coordinator verification.

## Dependency cache seeding

After these workflows are on `main`, manually dispatch both `installed-student.yml`
and `public-extract.yml` on the `main` branch (Actions UI: select each workflow,
Run workflow, branch `main`, then Run workflow; or `gh workflow run installed-student.yml --ref main` and
`gh workflow run public-extract.yml --ref main`). No push trigger is added for these workflows. Dispatch runs full checks;
only main non-PR runs can save their exact-key download caches after dependency
installation succeeds; later checks may still fail. The
public-extract matrix seeds its platform-specific keys; installed-student seeds
its Linux key. Platform, interpreter and lockfile changes require a new seed; a
cold or unavailable cache still installs from the index. PRs restore exact keys
but do not save them. These two installs enforce the hash-locked requirements;
convergence installs its separate requirements without this cache or hash-lock
guarantee. A dispatch does not establish that cache restoration or hosted CI
has succeeded: inspect the actual run and cache step results.
