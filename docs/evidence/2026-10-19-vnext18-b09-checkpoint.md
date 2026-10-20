# vNext18 B09 post-LINK12 checkpoint

This is an uploaded branch checkpoint, not merge, RC, or production acceptance.

- #298 merged as `d1691a8bf6a37fbe99285257641f56c774ac3e3c`. Fetched main: `0b9374de51330510303fd2fd7f3584455c92fb0b`.
- Fixed tested baseline: `4379913ab3ceb159c2181fb55a6a179377329818`. Command: `PYTHONPATH=.:core PYTHONDONTWRITEBYTECODE=1 LINK12_NATIVE_CORE=1 python3 -m pytest -p no:cacheprovider adapters/link_intake/tests -q`.
- Exit 1: **10 failed, 935 passed, 3 skipped, 1330 subtests passed**. All ten failed IDs are included in the retained c7b67 LINK12 baseline failure set; new failed IDs = 0. This comparison does not make the suite green. Eight fail due to missing local `gallery_dl`; two retain the provider 403 classification expectation mismatch (`needs_authorization` versus `failed`).
- Ordinary main reconciliation: `6a52a399bbfc344ee377e559de462006a98db03a`. `adapters/link_intake` is byte-identical to the tested baseline; the added main changes concern unrelated WeCom ingress. Original test baseline remains fixed.
- Independent headless review failed before execution: app-server EPERM, parent wait1, absent artifact; raw Codex exit unavailable from wrapper. No final review approval.
- Real evidence: local subprocess/socket transport paths and fixtures exercised by the suite. No live provider/send or production/RC acceptance.
- Next: restore approved review execution host, then independent immutable-head review and exact-head CI. Retain known baseline/environment failures and P2 follow-ups.
- Rollback: revert the scoped eventual feature merge; preserve business-state, receipt, UNKNOWN, usage and cancellation history.
