# VNext17 W02 · Composer / Queue / Steer C0 Seam Hook Proposal

Date: 2026-11-26  
Seat: W02 (`feat/vnext17-w02-composer-queue`)  
Base Candidate: `8c7d2abe27e414fb30df6d8884fcbb5c926e4ebc`  
Contract: `SEAM-V17.md#Seam-1`

---

## 1. Compatibility Design Already Active in W02

- `frontend/web/features/target_role/composer-control.js` checks `comp.querySelector('[data-act="chat:stop"]')` first:
  - **Before C0 updates `frontend/index.html`**: dynamically mounts `<button class="round stop-gen" type="button" data-act="chat:stop" hidden><span class="stopsq" aria-hidden="true"></span></button>` directly before `[data-act="stop-rec"]`, leaving `[data-act="stop-rec"]` exclusively bound to `U10` ASR.
  - **After C0 updates `frontend/index.html`**: reuses C0's static `[data-act="chat:stop"]` button in place with zero duplicate elements (verified in `V17-W02-2` with `preseedChatStop: true`).
- `frontend/web/features/target_role/feature.js` registers `'chat:stop'`, `'chat:interrupt'`, `'chat:steer'`, `'chat:queue-cancel'`, `'chat:queue-sync'`, and `'chat:send-mode'` at bootstrap mount (`bootstrap = ["target_role", "groups"]`), so `runtime.js` `ctx.route(...)` routes document clicks immediately even before `action-map.js` / `feature-lifecycle.json` are regenerated.

---

## 2. Exact Minimal C0 Patch for Shared Shell Files

### 2.1 `frontend/index.html` (+ `frontend/web/shell/import-manifest.json`)
Add static `[data-act="chat:stop"]` alongside `.round.send`, distinct from `.round.recb[data-act="stop-rec"]`:

```diff
--- a/frontend/index.html
+++ b/frontend/index.html
@@ -71,6 +71,7 @@
       <textarea id="input" rows="1" placeholder="派活或问进度"></textarea>
       <div class="rec" aria-live="polite"><div class="wave" id="wave" aria-hidden="true"></div><span id="rec-time">0:00</span></div>
       <button class="round send" type="submit" aria-label="发送"><svg class="ico"><use href="#i-send"/></svg></button>
+      <button class="round stop-gen" type="button" data-act="chat:stop" aria-label="停止生成" hidden><span class="stopsq"></span></button>
       <button class="round recb" type="button" data-act="stop-rec" aria-label="停止录音"><span class="stopsq"></span></button>
     </div>
     <input type="file" id="file-in" hidden><input type="file" id="img-in" accept="image/*" hidden>
```

> **Note for `tests/integration/i0/import.test.mjs`**: When `frontend/index.html` body changes, update `reviewed_body_sha256` (and `reviewed_body_reason`) in `frontend/web/shell/import-manifest.json` using `sha256(html.split('<body>')[1].split('<script type="module"')[0])`.

### 2.2 `frontend/web/shell/action-map.js` & `frontend/contracts/common/action-map.json`
Add `U01` action entries (leaving `"stop-rec": "U10"` untouched):

```diff
--- a/frontend/web/shell/action-map.js
+++ b/frontend/web/shell/action-map.js
@@ -88,6 +88,12 @@ export const actionMap = {
   "mention-menu": "I0",
   "mention": "I0",
   "chat:send": "U01",
+  "chat:stop": "U01",
+  "chat:interrupt": "U01",
+  "chat:steer": "U01",
+  "chat:queue-cancel": "U01",
+  "chat:queue-sync": "U01",
+  "chat:send-mode": "U01",
   "attachments:file": "U09",
   "attachments:image": "U09",
```

### 2.3 `frontend/contracts/common/feature-lifecycle.json` (+ `npm run build`)
Append `"chat:stop"`, `"chat:interrupt"`, `"chat:steer"`, `"chat:queue-cancel"`, `"chat:queue-sync"`, `"chat:send-mode"` to `target_role.actions` and run `node tools/build-feature-registry.mjs` to regenerate `frontend/web/shell/feature-registry.generated.js`.
