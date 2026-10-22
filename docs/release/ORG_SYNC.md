# Organization code sync

Generic code, scripts, tests and factual PR progress flow from source main to the organization repository. Active worktrees and unmerged branch files are never exported. OPEN / MERGED / CLOSED progress does not establish deployment or whole-product acceptance.

## Private configuration

Keep credentials, private personas, databases, conversations, raw captures and production snapshots in private configuration/data. Share example configuration. The source-only deploy/org_sync/private-policy.json never enters the organization snapshot. Public persona paths receive neutral templates. Export copies current files without importing private Git history; .gitignore alone cannot remove tracked private content.

## Automatic updates

.github/workflows/org-sync.yml runs on source main pushes, hourly checks and manual dispatch. It exports, checks privacy and syntax, runs Gitleaks, then updates sync/sanitized-main and one organization PR using ordinary commits. It never auto-merges. The inventory preserves organization-owned additions and refuses to overwrite organization edits to managed files.

Source Actions secret: MIMI_ORG_SYNC_TOKEN. Use a fine-grained token restricted to the target repository, with Contents and Pull requests read/write. Workflows permission is unnecessary because target workflows remain organization-owned. Never put a token in Git, logs or chat.

## Verification and rollback

Use Python 3.12 for the upstream vendored Python syntax:

```sh
python3.12 -B -m unittest discover -s deploy/org_sync/tests -v
python3.12 deploy/org_sync/export.py --source SOURCE_CHECKOUT --destination NEW_EXPORT --source-sha SOURCE_SHA --progress-json PROGRESS_JSON
```

Only Git-tracked files are exported; commit source changes first. First adoption uses an explicitly audited sync.py --baseline inventory. Later runs use the target .org-sync-manifest.json. Exact, file-scoped synthetic fixture exceptions do not exempt whole test files or new secret values.

Disable the workflow to stop automatic updates. Revert the source or target PR normally to roll back code, preserving independent organization commits and business data.
