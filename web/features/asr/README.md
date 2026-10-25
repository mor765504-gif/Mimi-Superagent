# ASR feature (U10)

`feature.js` default export: mount-v1 feature `asr`; actions `mic`, `stop-rec`,
`asr:cancel`, `asr:submit`, `asr:resume`, `asr:recover`, `asr:insert`.
Named `createASRController(ctx, options)` provides start/stop/cancel/submit/resume/
restore/insert/jobs/dispose. `capture.js` exports `createMicrophoneCapture` and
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

Python `server/features/asr/feature.py:register(app)` projects four U10 routes to
`app.services['asr']`. That service is the actual backend `ASRService` on the Core
writer and native processing guards, not a lab domain database. Frozen exact
payloads, wiring, tests, U09 recovery binding and remaining conditions are in
[INTEGRATION.md](../../../tests/features/asr/INTEGRATION.md).
