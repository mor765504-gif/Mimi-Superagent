# BR02 actual-main reconciliation

Dependency PR437 merged normally as 0a23e090a5e5a087477e318a68f30d01d71f0ce5 after six current-head checks succeeded. C0 fetched actual origin/main and explicitly merged it into the original BR02 branch, producing tested baseline 4ec1ceccdedb67693d477701e8256fa6af595140.

The ordinary canonical profile/cleanup suite passed **22, zero skipped**, with all five snapshot variables absent. This now uses actual merged-main ancestry, separately from the earlier real stacked construction tree. Producer bytes remain the frozen c446 profile implementation.

The first post-main attempt had 1 failure / 21 passes: a spawned cross-process lock probe did not exit inside its existing 10-second join. Its parent and child were later independently confirmed absent. C0 retained that failure, reran the exact failing case (1 pass), then the full affected group (22 passes, 11.03 seconds). No timeout, assertion or scope was changed; the startup delay's cause remains unconfirmed.

PR436 still requires normal checks on its new current head before merge. This reconciliation is not a CI, production, real-customer or complete R-B01/D03 acceptance claim. Controlled Linux normal/profile/crash evidence is retained at its exact earlier source/environment.
