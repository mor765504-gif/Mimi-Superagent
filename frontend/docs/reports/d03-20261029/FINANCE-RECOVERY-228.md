# Financial consumer recovery228

The prior225 combined consumer failed after150.502s at lost-resume UI recovery. The owned Core had committed and restarted, but a replacement enterprise producer encountered503 during initial context acquisition, rendered unavailable and never tried to reacquire context/watch. Old202 acceptance and failed225 are retained.

The scoped fix retries only startup context/watch HTTP503 with seven bounded waits totaling15.75s. Every attempt obtains fresh context and validates a fresh watch before publishing ports. Denied/malformed scopes remain closed; disposal cancels pending retry. It does not automatically query/resume a financial effect, replay a task, or reload the page.

C0 reviewed the two-file patch d60615a0e963a2a39e33bb660c65b3cbff865d34d592b8247769f4320b5e003e and tested a source-only snapshot of UIparent e0c3c3b46f0732efd3e53d5dc7e1c6fc7f8c8b10 plus that exact patch, against backend54fed5d3d4ad4017575765ee59d5db24abbc9d56. Reconnect and existing enterprise tests passed. The unchanged actual Core/HTTP/Chrome double-crash financial consumer then exited0 in48.817843s. No final reload or weakened crash/assertion was used.

Independent readback verified two real owned Core SIGKILL/restarts, attempt1, last-selector calls0, same-page original without final reload,14 exact PDF206ranges (2d31534fce2e7cc0a462ebaac864677a465bf0491c9871cd862586e1b0543114), and350 current export bytes matching Store (SHA256 d352a1df970ef8ab29e128f4b8e564483d485e8f21dd5dd8e7b8bc33e496a7c1). The synthetic meeting confirmation also reused the same receipt. The final owned Core child exited0.

C0 promoted byte-identical enterprise.js and reconnect tests from the tested snapshot to this actual UI construction tree. The producer SHA256 is38c725be745295360002f7e1e36664d0803773e89390791e36faac0c5c1975d2. Test artifacts, source maps, PDFs, screenshots, profiles and databases remain private. This is controlled synthetic-identity/public-material acceptance, not GitHubmain, current-head CI, customer/human/provider/production or full36-line D0.3 acceptance. Original run/T0/allhistory/no-deadline decision remain unchanged.
