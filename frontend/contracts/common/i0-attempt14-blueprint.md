# I0 a14 bounded shared model-host materials port

Goal: allow the isolated model host to compose the existing AttachmentMaterials
with fresh private staging/registry, explicit text/plain + image/png policy and
the actual HermesMessageReader(native.client.open). One existing Core Store and
one attachment service remain authoritative. No personal binding is required.

Inputs: UI start 51203c1b0297bcd879ade280e9bfef9931dd5758; backend
9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146. The exact a14 manifest's three UI
test-owned heads are locally merged, preserving ancestry; backend inputs were
already ancestors. Assembled UI d3d4ea9614a027b372e1e76c625d0e1d7d77f31e.
Existing fetched mains remain UI 9ae1cf96d2100e85f8e58ef78d535088d339df36 /
backend 6c09ec925395ead87fd97c95198a6c34b3db872d. No remote operation.

Interface: build(..., materials=None) accepts trusted registry_root/allowed_mimes
configuration; the host supplies the actual native reader. CLI
--generic-materials selects fresh state/materials and text/plain,image/png.
ASR ports are composed first; a combined configuration retains their registry
root, audio MIME policy, MM bindings, native authority and recovery guard.
Conflicting registry roots fail rather than replacing authority.

DAG: manifest merges -> shared host/CLI -> native attachment browser proof.
The same host change -> combined generic+ASR local fake transport check.
U09 a7 projection remains concurrent and separate; no U01/U09 product edits.

I0 write ownership: tests/integration/ui26/model_host.py,
tools/run-ui26-model.py, bounded I0 test drivers under tests/integration/ui26/
and tools/tests/native/, contracts/common/i0-attempt14-*. Local raw logs and
isolated state are retained, never cleaned or committed as raw databases.

Acceptance: exact native/Core upload, one U01 send, native original binding,
history readback, authorization denial; preserve the existing 0/2 history
controls FAIL. Combined ASR must retain actual request authority and same guard
and complete only against the existing fake transport/key/account/audio path.
No real ASR, provider/credentials, SSH, production, outbound or STATE changes.
No unchanged full suites. Independent LunaHigh review belongs to the later C0
phase, not this worker. No recursive/native agents.

Rollback: scoped reversal/removal of this uncommitted shared host/CLI/test
delta by C0, preserving exact manifest merge ancestry and all original failure
evidence/state. No reset, ref switch, force, push or production rollback.
