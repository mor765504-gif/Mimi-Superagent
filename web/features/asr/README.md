# ASR feature (U10)

`feature.js` default export: mount-v1 feature `asr`; actions `mic`, `stop-rec`,
`asr:cancel`, `asr:submit`, `asr:resume`, `asr:recover`, `asr:insert`.
Named `createASRController(ctx, options)` provides start/stop/cancel/submit/resume/
recover/restore/insert/jobs/dispose. `capture.js` exports `createMicrophoneCapture` and
`encodeWav`. `client.js` exports `createASRClient`, `createMaterialsPort`,
`blobBase64`.

Recording captures microphone PCM into mono 16-bit WAV at the actual AudioContext
sample rate, with a 30-second cap matching the prototype. It does not use the
prototype's recording stub or fixed text. The existing composer, timer, mascot
moods and mic/stop action names are reused; an ASR status/preview row is appended
inside the composer. No chat message is sent by this feature.

Consumes U09's registered MaterialRef via its actual upload/policy/lookup routes.
Consumes U01's requested `chat:draft-capture` and `chat:draft-insert` actions and
`chat:session` event. Missing draft ownership produces a visible error rather
than inserting into an arbitrary textarea. These producer actions are not
claimed to exist until U01 integrates them.

Before upload, U10 saves only the original request/upload keys, session/draft
identity/revision and options in profile/principal-scoped sessionStorage; the
exact MaterialRef is added after U09 confirms registration. These hints survive
a reload in the same tab. They are not a material/job authority, and contain no
raw audio, preview URL, transcript, credential or grant. Audio exists only in
memory until U09 adopts it. Storage failure prevents the initial upload.

`asr:recover` first checks for the original persisted job. Without a job it
queries U09 lookup by the original upload key and idempotently prepares the same
source/options/draft. A definitive missing/incomplete registration can be retried
only with the original still-local bytes and key; ambiguous lookups never permit
re-upload. If bytes never reached U09 and reload discarded the local Blob, the
row stays unknown with a visible source-missing error. Recovery never submits:
prepared jobs retain the explicit submit control; claimed jobs use resume only.
Matching authority receipts remove the local hint. `style.css` scopes readable
status/action controls to U10 only.

Python `server/features/asr/feature.py:register(app)` projects four U10 routes to
`app.services['asr']`. That service is the actual backend `ASRService` on the Core
writer and native processing guards, not a lab domain database. Frozen exact
payloads, wiring, tests, U09 recovery binding and remaining conditions are in
[INTEGRATION.md](../../../tests/features/asr/INTEGRATION.md).
