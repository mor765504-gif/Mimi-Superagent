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
