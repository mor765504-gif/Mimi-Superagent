# Isolated infrastructure helper observations

2026-11-11. Scoped helper repair `51b2f6d5cbf6388e0f380b97eb64dbd23a4e0d3e` covers dry-run behavior, namespace ownership, policy overlay ownership and proxy-check process/results. Production VPN, host routes, firewall and interfaces were not changed.

Local checks passed 60 scoped tests and 57 contracts with real socket/process effects prohibited. Root then transferred the exact five-file helper package and executed its Linux acceptance runner in unique, loopback-only network namespaces. No physical interface, veth, external route or DNS was configured.

Observed PASS: dry-run rendered with zero commands; actual nft load, UID-rule readback, unload and namespace cleanup; failed duplicate-name acquisition preserved the existing namespace inode and marker ruleset; actual /proc child socket ownership rejected an unrelated process and an occupied port. Exact child termination/reaping and listener removal passed. A real local TCP marker exchange through fake sing-box/curl executables passed; actual fixture exit7 and child exit23 propagated as failures. No owned namespace remained pending.

These results establish helper lifecycle and local process plumbing. REALITY/SOCKS authentication, real curl integration, external traffic enforcement and deployed use remain unverified. The previously inferred unqualified established-flow policy issue RP1-03 is separately assigned against the adopted strict-output invariant and is not closed by loading a ruleset.

The policy overlay preserves adopted S2 disabled-copy behavior. Replacement requires retained ownership metadata; stripped ambiguous policy-shaped rules remain untouched and return an explicit error requiring the trusted baseline or marked candidate. This may also reject an indistinguishable user-defined rule. No production policy was applied.

Original before-failure observations, exact source hashes and raw Linux receipts remain in the existing private infra-helper evidence directory. Source rollback does not alter a running network configuration. This package has no production rollout result.
