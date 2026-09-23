# RuncaiHub

RuncaiHub is the Git-managed application and program-control-plane repository for the v3.1 master blueprint.

The initial commit records source-controlled runtime snapshots and the read-only B0 evidence baseline. It does not deploy code, alter production data, or allocate a production migration number. Runtime snapshots remain provenance inputs until the source-aware R0 implementation plan is executed and verified.

## Repository boundaries

- vendor/runtime/: exact local copies of runtime source matched to deployed hashes where the B0 evidence says a match exists.
- docs/baseline/: B0 evidence and decisions carried forward with provenance.
- docs/superpowers/specs/: approved architecture specifications.
- docs/superpowers/plans/: executable implementation plans.
- src/, tests/, and migrations/: reserved for reviewed RuncaiHub implementation work; no production deployment is implied by their presence.

## Safety boundary

Production SSH, database writes, deployment, grants, external messaging, push, and merge remain separate gates. The repository must preserve the distinction between observed runtime versions, imported snapshots, and verified RuncaiHub releases.
