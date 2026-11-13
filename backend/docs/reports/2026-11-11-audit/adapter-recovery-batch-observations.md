# Adapter recovery batch: fixed scoped observations

Observed 2026-11-11. The integration base is assisthub `230b2758c0e6d42e73619f7cf5141ee555b5594e`; the reviewed repair hashes are listed in the adjacent manifest. These results do not establish production or whole-product acceptance.

- Lark first/current/replacement and transition sends now persist the original card, target, UUID and retry window before the effect. UNKNOWN preserves those bindings across exit, rejection, expiry and clock rollback. The pending-current field joins existing backup protection; unresolved effects must be preserved if rolling back.
- Link media argv accepts its existing optional fake-IP argument. Reader clones retain parent cancellation, and owned media descendants are reaped when cancelled. XHS resolutions retain their own trusted fetcher context instead of borrowing a different call's context.
- Whole-WAV coverage is saved atomically with result_pending and validated during generic recovery without a second provider call. Manual host projection preserves extended bindings. Zero-duration timed ASR segments remain UNKNOWN; untimed segments retain their original contract.

An independent reviewer reproduced seven failures/errors on the frozen original and passed the same seven checks on the repairs. Root reran all seven against the assembled working tree: 7 PASS. Root also separately reran the 19 new Lark regressions: PASS. Independent affected suites returned Lark 110 PASS, multimodal 198 PASS, link 272 PASS with 14 public-network opt-ins NOT_RUN. Counts overlap and must not be summed as unique coverage.

Original failures and environment diagnostics remain private: wrong/missing Python dependency, external backup destination requirements, AF_UNIX path length, and the first bare-HTML XHS fixture. Final tests retained behavioral assertions, used explicit existing interpreters and isolated synthetic transports. No live external sends, media downloads, ASR calls, or production changes occurred.

Fresh installed selection and the actual production paths remain separate verification work. The review read every changed hunk, new regression logic and named recovery/cancellation consumers; it is not a full audit of all unchanged adapter source.
