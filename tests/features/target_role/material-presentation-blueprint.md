# Bounded U01 material fallback presentation blueprint

Input: own UI 2c34c86b2aab81b7f75ff54fbabf2b443be63514 / backend 679dad33c6dbf9c481f721aef30203584ab2e34f. Runtime: C0 provisional `.local/rc-a14-u09a7` and adjacent manifest (UI 18351e92c0be9fa5a3f0070718f1f1e9f405eb02, backend 9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146, U09 leaf 5da9f8193beb5ef4adc8dd4457633509912e9f52).

Only product writes: U01 `web/features/target_role/feature.js` and a narrowly scoped presentation helper in the same directory. No transport/backend/model/state mutation. Existing dirty/untracked evidence preserved.

DAG: preserve a7 normal browser harness -> add U01 presentation assertions -> reproduce original JSON dump -> apply helper and fallback integration -> fresh frozen copy with only declared U01 leaves -> rerun same harness and focused async/adversarial checks -> hash/report to C0. No agents or Git mutations.

Interface: after existing synchronous `chat:projection`, reuse public `attachments:history-render({session_id,message_id,element})`. U09 owns validation, coalescing, phase invalidation, chips, errors and cleanup. U01 consumes its receipt; no extra HTTP client/cache/subscription/domain writer/parser. No U09 contract change required.

Exact writer: frozen `server/features/target_role/feature.py:161` appends two LF, triple-backtick mimi-materials LF, Python `json.dumps(refs, ensure_ascii=False)` (comma/colon spaces), LF triple-backtick. Construct only that exact suffix from identity-validated canonical bound receipt refs, then `endsWith`/slice once. Do not parse arbitrary user text or strip by marker/regex. Require nonempty bound receipts, canonical verified USER identity and matching message/session on every row. Differing serialization/order fails closed (keeps text). Preserve entire original prefix including manual fences, whitespace and any earlier identical block.

Async guard: per-node latest operation, connected same node and fallback span, current view/binding/session/message/presentation key/content, no U13 record, and undisposed owner. Repeated projections keep U09 cache; empty precommit receipt does not memoize presentation and final postcommit projection retries. Current errors report through U09's existing historyError; unavailable attachment feature alone keeps original text.

Acceptance: unchanged 13 a7 checks plus original human prefix/2 usable controls/no dump after normal send and reload; exact native/model envelope/refs and one model turn; fake/unbound/mismatched/manual fences preserved; late A/B, replaced content/DOM, U13 markup, coalescing and cleanup. Source copy inventory must show only U01 leaves. Tests use authored synthetic files and explicitly fake loopback model; no ambient/production data.

Rollback: C0 normal scoped reversal of U01 leaves. Preserve all failed states. Final acceptance is joint independent Luna U01/U09/I0 review and C0 collected candidate, not this worker's declaration.
