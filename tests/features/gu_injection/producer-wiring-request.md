# Exact shared-owner insertion request

Owner U01/I0: insert after trusted session authorization and native payload validation, directly before the existing Hermes native session chat/chat-stream call:

```python
injector = app.services.get('gu_injection')
if injector is None:
    raise ApiError(503, 'GENUI_UNAVAILABLE', 'UI capability injection is not registered')
try:
    native_body = injector.prepare_session_chat(
        request.auth, session_id, native_body,
        trusted_instructions=host_owned_instructions,
    )
except PermissionError as error:
    raise ApiError(403, 'GENUI_SESSION_FORBIDDEN', str(error)) from error
except ValueError as error:
    raise ApiError(503, 'GENUI_CAPABILITY_INVALID', str(error)) from error
```

`native_body`, `session_id` and `host_owned_instructions` stand for the existing producer's actual locals; they are not new transport APIs. Both standard and streaming sends, including U14 ordinary next-turn sends, need this same insertion. Existing trusted system_message/instructions policy is passed via the explicit trusted argument, never recovered from user JSON. No HTTP capability write route or user-supplied principal is authorized.

I0: make the isolated/deployed AssistHub root importable and package `deploy/hermes/ui26_gu_injection.py`. Register U07's trusted profile-to-capabilities provider before U26 if profile is an ID. Then discover U26 via mount-v1's existing feature loader. Exact fields/defaults and direct Hermes hook alternative are in `server/features/gu_injection/INTEGRATION.md`.

No shared files, migration registry, root package, lock, CI or production services were changed by U26. No new SQL fragment is needed because this feature holds no domain state.

C0 verification commands after wiring (use the actual integrated candidate paths):

```sh
node tools/export-genui-catalog.mjs
python3 -m unittest discover -s tests/features/gu_injection -p 'test_*.py' -v
GENUI_CATALOG_EXPORT="$PWD/prompts/genui/catalog.generated.json" python3 -m unittest discover -s .local/backend/tests/ui26/gu_injection -p 'test_*.py' -v
U13_CATALOG="$PWD/web/shared/genui/catalog.js" U14_ACTIONS="$PWD/web/features/gu_actions/actions.js" node --test tests/features/gu_injection/test_export.mjs tests/features/gu_injection/test_composition.mjs
```

Use Node 22's `--experimental-default-type=module` before I0 package metadata arrives; this host's Node 26 rejects that removed flag and natively detects ES modules. C0 then uses the existing authorized U01 normal and streaming transport, captures the actual prepared native body and U01 events as `{native_body, events}` in an **external temporary file**, and runs:

```sh
node tests/features/gu_injection/verify-captured-turn.mjs --catalog web/shared/genui/catalog.js --capture /path/to/actual-observed-turn.json
```

Do not put raw private/live conversations in Git. The checker validates structure/completion/version only and never calls a model. C0 must establish model/runtime provenance, observe actual controls and next turn (including current state/native identities), and verify ordinary-text output received on a real non-UI channel. Text-prompt unit checks and a page's plain preview do not replace that channel observation. Luna independently accepts the same candidate only after those observations. No network/cross-machine action is required of this worker.
