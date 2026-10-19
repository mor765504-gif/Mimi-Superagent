# LINK12 disk-exhaustion preservation checkpoint

The controller stopped writes after macOS APFS free space fell to about 57 MiB; the shared VM volume consumed 32 GiB and swap reported 33,024 MiB used. This is a recovery checkpoint, not a tested release.

Stable parent before the pending AV host integration: `90f599767d65cab6a2cbcb5a10ed5c84e5d18fe9`. Seven changed/new source files were copied into a private verified archive (106,869 bytes uncompressed). The failed content_export.py patch left that file identical to HEAD; no truncation was observed. Existing tested baselines in the main LINK12 plan remain unchanged.

This commit preserves the unfinished AV shared wiring exactly as found. Syntax inspection is not functional verification. Resume from this worktree only after sufficient disk headroom is available; review the pending diff, finish the shared hook/deriver/offline integration, run affected checks and final CI. No production deployment or external test message was sent.

The previously verified GitHub-hosted clean CI covered `8b8d5f1da5e19e82eb0abf69125f556c904d6988`, not this checkpoint. Preserve the original self-hosted failures and platform-specific blocked/partial states.

Pending source paths:
- `adapters/link_intake/media_backend.py`
- `adapters/share_intake/document_deriver.py`
- `adapters/share_intake/link_host.py`
- `adapters/link_intake/auxiliary_capture.py`
- `adapters/link_intake/tests/test_auxiliary_capture.py`
- `adapters/share_intake/av_content.py`
- `adapters/tests/test_link12_av_host.py`

