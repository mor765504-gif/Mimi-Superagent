# UI26 native source and approval issuer — event325

Normal configured UI26 host composition can now bootstrap a native source before any material exists, then bind an actual scoped AttachmentMaterials original. Source ownership and current native user history come from trusted host callbacks; browser JSON and the existence of an uploaded file are not permission. Original selection, read approval and processing approval use separate existing signed purposes. Missing configuration, wrong scope, revoked/closed source and unavailable history deny. Existing school-lark behavior is preserved.

The change addresses two reproduced private-candidate failures. A signed processing event missing from trusted current history previously issued a ticket; an existing read ticket previously remained allowed after its approval history role changed from user to assistant. C0 reproduced both on295, exit1 each. The305 repair checks the current signed source/read/processing event identity, role, session and content at issue/check/final release. Independent reviewer314 reran the original counterexamples unchanged except source pin: both passed on305. No immutable-history assumption or new permission database is introduced.

## Fixed source and C0 validation

C0 fetched actual main and normally reconciled the original backend feature worktree to `914ebb88990507c6754299d05ffbb9b6026840ca`, preserving other owners' documentation/assets. The exact four product files from305 were applied and byte-compared with its frozen source: Core material_authority.py / processing_authority.py, deploy/mimi_cli/ui26_host.py and new ui26_native_material.py. Formal Core schema remains38. The portable321 test adds core/tests/test_ui26_native_material.py with generated tiny PDF bytes and explicitly synthetic identities/history/signing key; it requires no UI repository or dataset.

On the actual promoted worktree with Python3.11.16 and no source override, C0 ran:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONPATH="$IB:$IB/core" python -B -m pytest -p no:cacheprovider core/tests/test_ui26_native_material.py core/tests/test_material_authority.py -q --tb=short
```

**PASS:8 tests and5 subtests in9.19s, exit0.** These exercise actual Core UDS, source/attachment operations, Policy and signature verification, current-history changes, public socket/default-denial, revoke/cancel/EOF and the existing school-lark wire path. Private record: original lane e9-325-C0-portable-actual-issuer-result.json. C0 separately asserted all four changed module origins were the actual integration root and ran the five305 UDS scripts successfully, including the original missing processing history / changed read-history checks and final releases (e9-323-C0-actual-promoted-issuer-tests.json).

## Scope and remaining gates

This is a source/authorization component delivery, not full first-import or real U01/customer acceptance. Synthetic ownership/history/signers are labeled fixtures. The actual maintained U01 history provider, concurrent callback/consumer transaction semantics, real credentials and production configuration remain unverified. New remote checks and normal PR merge are separate.

C0's actual first-upload HTTP/Chrome probes reached registered original upload, cancel/reupload and prepare with zero parses. The subsequent read approval returned200, but the UI did not advance after its observation scope reopened;322 remains FAIL with normal owned browser close. That consumer lifecycle issue is tracked separately in F03-D324 and is not erased by these backend passes. Full original D03 all36/CONTROL/RUNTIME remains active, without a deadline.

Rollback uses a normal scoped source revert. No production service, native account, credential, model/provider, persistent network/ACL setting or user asset changed. Private PDFs/audio, session/DB data and raw logs remain outside Git.
