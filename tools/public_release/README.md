# Private public-release preparation tools

These tools prepare a new local review candidate. They never publish, change visibility, push, merge, or rewrite the private archive. Keep this directory and `backend/deploy/org_sync/` in the private source repository; neither belongs in the public candidate.

## Current status

The combined source is not accepted for public release. See `docs/public-release/2026-11-03-audit.md` for actual checks and blockers. A successful automated bounded scan is not semantic privacy approval, a license grant, a full functional equivalence claim, or permission to publish.

The original backend exporter is reused for backend templates and sanitization. The coordinator adds frontend selection/transformation, immutable input checks, protected attribution checks, bounded decoded-text scans, an external review manifest, and a genuinely independent Git object database.

## Reproduce from an authenticated private checkout

Use a new isolated checkout of the engineering branch. Do not run this from a dirty checkout and do not make the private archive public.

```bash
# These variables are operator inputs. No value is inferred from production.
git clone --no-hardlinks "$PRIVATE_REPOSITORY_URL" private-input
git -C private-input checkout --detach "$REVIEWED_PRIVATE_COMMIT"
mkdir -p release-review
python3 -B private-input/tools/public_release/export_candidate.py \
  --source "$PWD/private-input" \
  --destination "$PWD/public-candidate" \
  --revision "$REVIEWED_PRIVATE_COMMIT" \
  --report "$PWD/release-review/candidate-report.json"
```

Exit `1` / `BLOCKED`: input/content validation failed; no release candidate is produced. Resolve the exact cause in the source-side policy or export rules, add a regression, and retry to a new destination. Never ignore a failure or copy staging files into a release.

Exit `2` / `SEALED_UNAPPROVED`: the bounded automated checks passed and a local Git candidate exists, but publication is still forbidden. Read every blocker in the external report. There is deliberately no auto-publication exit path.

For connector-retrieved files, `--inventory` accepts the complete, untruncated GitHub recursive tree at the exact `--revision`, and `--source-date` requires the actual commit date. The coordinator verifies all selected source blobs and modes against that inventory. This is a trusted-input workflow; it is not proof that an arbitrary operator-supplied manifest was authenticated by GitHub. Do not synthesize a revision or silently truncate the tree.

```bash
python3 -B -m unittest discover -s private-input/backend/deploy/org_sync/tests -p 'test_*.py'
python3 -B -m unittest discover -s private-input/tests -p 'test_public_release.py'
```

## Candidate scope

The inherited backend roots are retained subject to explicit exclusions, including portable service code, schemas, integrations and generic tests. Private construction/history/evidence, source-side policies, private Git provenance and personal configuration are excluded or replaced. The frontend retains runtime web/server modules, required contracts and GenUI prompts; its runtime feature index is projected into `frontend/contracts/features.json`. Selected existing tests and a generated local host test remain executable. Neutral demo data and a geometric avatar placeholder replace the original personal examples and embedded bitmap.

**Known scope blocker:** the inherited blanket `vps/**` exclusion removes some unique collector/API implementations. The documented legacy API release versions are also inconsistent with one retained wrapper. The present scope must not be described as complete product preservation. See `docs/public-release/RUNTIME-SCOPE.md`; resolve that portable dependency closure before approving a release. Do not blindly restore the entire VPS snapshot.

Third-party licenses, copyright, upstream URLs and pins must remain intact. Scanner findings in attribution text require exact review, not a vendor-wide secret exemption. The repository currently lacks a complete first-party license decision. No MIT or other blanket license is invented by these tools.

## Approval boundary and proposed later publication

Before requesting approval, present the exact candidate commit, candidate manifest, file counts/scope, substitutions/exclusions, functional results, remaining limitations, license/media decisions, and proposed destination repository name/visibility.

Only after explicit approval: create a separate empty destination repository; push only the inspected candidate `HEAD` to its new `main`. Do not mirror, push all refs/tags, use the original private repository as a public destination, or copy its Git object store. Re-read destination visibility, single-root ancestry, author/committer, tree manifest and remote refs after the push. Keep the full-history source archive private.

Private reports and functional diagnostic trees are not publication artifacts. There is no release command in this tool.
