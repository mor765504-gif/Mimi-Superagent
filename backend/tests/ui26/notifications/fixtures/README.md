# PR369 receipt-helper code fixture

`pr369-receipts.patch` is the byte-exact `adapters/notify/receipts.py` diff
section from the supplied PR369 evidence patch. It contains upstream source
code only: no receipt records, credentials, sessions or private user data.
It is not installed into the product or consumer.

Pinned provenance (the supplied evidence snapshot, not current PR status):

- Repository/PR: [mor765504-gif/Mimi-Superagent#369](https://github.com/mor765504-gif/Mimi-Superagent).
- Head: `dbb2856a91266847e2d4f10c726ed036f702a28b`.
- Base: `17faf456d51afcf68d05fad941dd8d200b70358c`.
- Source file: `adapters/notify/receipts.py`; diff index `590f4d744..4735801b2`.
- Supplied full patch SHA256: `f6cb852c121ed32eb8764c00b82273a01c82286cb21ba24feac85ab1ed5da117`.
- This scoped fixture SHA256: `4795f07c55fbec581a0c620a84afcb15db42bfd01a6ad814fab731e08b0aee59`.

Extraction: select the full diff section beginning with
`diff --git a/adapters/notify/receipts.py`, ending before the next `diff --git `.
Preserve bytes, including the final blank line. The original lab evidence
(`.local/upstream-evidence/upstream-369.{patch,json}`) remains unchanged and
is not needed to execute the backend test. The test checks the fixture hash
before compiling the same added helper code as the original assertion.

From a backend checkout, with only standard-library Python dependencies:

```sh
PYTHONPATH=.:core:core/tests python3 -B -m unittest test_ui26_notifications.NotificationTests.test_supplied_pr369_successful_receipt_helper_is_consumed_when_present -v
```

The test temporarily supplies this helper to the actual receipt projection and
uses synthetic ACKs in a disposable Core database/spool. A PASS proves helper
compatibility, not installation of PR369, actual producer composition or live
remote delivery. Those remain separate I0 integration/live conditions.
