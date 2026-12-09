# Private paired-source exporter

These source-side tools and the backend private policy are private inputs and are not included in the candidate. The exporter reads a complete, authenticated recursive tree inventory and verifies each selected source blob and executable mode against it. It creates a candidate directory with no Git metadata. It never publishes. The coordinator owns source snapshot creation and public repository decisions.

```sh
python3 -B tools/public_release/export_candidate.py \
  --source /absolute/private-source --destination /absolute/new-candidate \
  --revision REVIEWED_COMMIT_SHA --inventory /absolute/recursive-tree.json \
  --source-date ACTUAL_COMMIT_DATE --report /absolute/private-report.json
```

The input tree must be complete and untruncated and must correspond to the actual assembled source commit, including all release files. A caller-supplied inventory is not self-authenticating. Exit 1 means blocked and no candidate; exit 2 means local scan passed but the candidate remains unapproved. Independent semantic, attribution, license, binary, function and runtime review remains required.

The frontend transformation retains the current brand PNG pixels while validating PNG chunk CRCs and removing private metadata. This does not establish brand ownership or complete semantic review. The explicit portable VPS list includes the legacy API and WhatsApp collector source; version compatibility and remaining dependency closure remain to be proved. Other production snapshots are excluded. Current export gaps and actual tests are recorded in the private lane receipt, not in this public candidate.

## Canonical development layout

The canonical source uses root-level backend modules and `frontend/`. Select it
explicitly with `--layout canonical`. Its inventory-bound `sources.lock.json`
marker must declare `backend` as `.`, `frontend` as `frontend`, and `mac` as `mac`.
A simultaneous `backend/` source or symlink is rejected. Paired release inputs
continue to use `--layout paired`, the default.

The canonical adapter projects only existing backend-policy inputs, selected
frontend code, host assets, convergence requirements and the three portable
runtime tools into a disposable paired input. The inherited exporter applies
its unchanged privacy, license, binary and semantic-review gates to that input.
The root's private development guides are excluded. The product guides retained
from the frozen product source live under `tools/public_release/guides/` and map
to the release root and `docs/`. The inherited product LICENSE is retained byte-identically beside those guides
and maps to artifact root when the canonical root has no license. This preserves
attribution while the existing license-scope review remains required.
Original two-source import pins remain historical.
The private report records the actual canonical source SHA and every projected
source path. It remains outside the artifact, as do the lock and private policy.

```sh
python3 -B tools/public_release/export_candidate.py \
  --layout canonical --source /absolute/frozen-assisthub \
  --destination /absolute/new-candidate --revision FROZEN_ASSISTHUB_SHA \
  --inventory /absolute/authenticated-complete-tree.json \
  --source-date ACTUAL_COMMIT_DATE --report /absolute/private-report.json
```

Run `tools/public_release/check_candidate_runtime.py CANDIDATE_PATH --label CANDIDATE`
against the produced paired distribution. The finite offline installer gate is
`CANDIDATE_PATH/backend/.github/scripts/check_public_extract.py`. Supply its explicit
source, destination, profile, work root, Python executable and optional Node path.
Neither command establishes native-provider, production or publication acceptance.
The private exporter remains a maintenance tool in canonical source. It is excluded
from product distributions by the inherited publication policy.

The exporter writes a small public `release-layout.json` declaring the paired
artifact paths. This lets `tools/superagent.py sources` and `check` validate a
release distribution after the private source lock is removed. Missing or changed
markers fail validation. This marker contains layout only. The actual source SHA
and source-to-artifact mapping stay in the private report.
