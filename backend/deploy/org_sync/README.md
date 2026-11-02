# Organization sync reconciliation

The exporter supplies sanitized source files; `sync.py` reconciles them with a single-writer target checkout. Target workflows and target-only additions remain organization-owned. No source history is copied. `publish.py` still requires retained-tree gitleaks before staging/committing, uses ordinary fast-forward pushes, and updates one reviewable PR without automatic merge.

For an unchanged managed file, the new export replaces it (or removes it when source removes it). Organization text edits are merged with incoming source using the previous source bytes as a three-way base. Initial v1 adoption can recover that base from **target Git history** by matching the recorded SHA256, never by guessing a revision or reading private source history. Keep full target history (`fetch-depth: 0`, already configured). History reads disable lazy network fetching. If incoming bytes still match the baseline digest, they supply the base directly.

The target `.org-sync-manifest.json` upgrades from v1 to v2 on reconciliation. `files` records accepted source baselines, not hashes of organization-overlaid outputs. `bases` stores UTF-8 sanitized source text only for overlaid or unresolved merge paths; entries are digest-bound and privacy-scanned. Successful overlays advance their source base on every upstream change. Clean/converged paths need no stored contents. The manifest does not contain a repository snapshot or organization text. `source_sha` identifies the latest **attempted** export; it does not establish that every path synchronized.

Overlapping text changes, binary drift, missing bases, target deletions, source deletion versus target edits, and new managed-path collisions retain the organization file (or its absence). Other managed paths continue. `conflicts` records each precise reason and the incoming digest/mode or deletion; unresolved managed paths retain their previous source baseline. A collision is not adopted, even when bytes match. Repeating identical inputs leaves all file bytes/modes and inventory unchanged and publisher makes no new commit. Later source edits are reconsidered against the retained base, rather than becoming permanent organization overrides. To resolve a pending conflict, edit the target to the desired reconciled content and rerun; do not manually replace inventory digests with target hashes. For an unrecoverable base or intentional collision, coordinate explicit adoption using an audited baseline or restore a trustworthy target-history base; do not guess or blindly overwrite.

Every export and resolved text output passes privacy and existing Python/shell syntax checks before any target writes. Unresolved conflict markers are rejected. Symlink, traversal, nonregular-file, protected inventory path, digest, and staging-race checks remain fail-closed. Invalid privacy/syntax/inventory inputs refuse the run before application; a per-file merge conflict is a partial result rather than an all-file refusal. Warnings list paths/reasons only in the PR body, Actions summary, and log. `sync.py` emits `PARTIAL` for pending paths while allowing useful updates; a successful publisher exit does not certify full synchronization. Retained organization content remains subject to mandatory gitleaks.

Local verification (Python 3.12):

```sh
python3.12 -B -m unittest discover -s deploy/org_sync/tests -v
```

Tests use synthetic exports and real loose Git objects built in temporary directories. They execute only read-only Git history commands and repository-free `git merge-file`; GitHub/publication calls are mocked. No test creates a commit via Git, connects to a remote, or runs a real sync.

Coordinator canary commands, **not executed by this worker** (use an already authorized environment and separate clean source/full-history target checkouts; keep the token in the existing environment):

```sh
# SOURCE_CHECKOUT must be clean and at the coordinator's reviewed commit.
# PROGRESS_JSON is the coordinator's existing source SHA/date/PR metadata artifact.
# EXPORT_DIR must not exist; TARGET_CHECKOUT is the disposable full-history target checkout.
ORG_SYNC_PYTHON=python3.12
SOURCE_SHA="$(git -C "$SOURCE_CHECKOUT" rev-parse HEAD)"
"$ORG_SYNC_PYTHON" -B -m unittest discover -s "$SOURCE_CHECKOUT/deploy/org_sync/tests" -v
"$ORG_SYNC_PYTHON" -B "$SOURCE_CHECKOUT/deploy/org_sync/export.py" \
  --source "$SOURCE_CHECKOUT" --destination "$EXPORT_DIR" \
  --source-sha "$SOURCE_SHA" --progress-json "$PROGRESS_JSON"
gitleaks dir "$EXPORT_DIR" --redact --no-banner \
  --config "$SOURCE_CHECKOUT/deploy/org_sync/gitleaks.toml"
# Publishes only the normal sync branch/PR; does not merge or deploy.
"$ORG_SYNC_PYTHON" -B "$SOURCE_CHECKOUT/deploy/org_sync/publish.py" \
  --target "$TARGET_CHECKOUT" --export "$EXPORT_DIR" \
  --repository Mimi-personal-agent/assisthub
```

Review the organization README overview, an unrelated source update, every warning and pending inventory entry, retained target workflows/additions, gitleaks result, and normal PR diff. Repeat with a fresh full-history checkout and identical export; verify the remote sync branch SHA stays unchanged and no new commit appears. A later source edit must either merge or remain explicitly pending. Local fixtures do not replace this real canary.

Rollback: stop scheduling via the coordinator if necessary, close the unmerged sync PR, or revert a merged sync PR normally, including its inventory changes when restoring pre-v2 code. Old `sync.py` safely refuses a v2 inventory; do not relabel v2 as v1 or drop base/conflict data to force it through. Preserve independent organization commits, history, workflows and business data; no reset, force push, auto-merge, or target history rewrite.
