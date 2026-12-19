# Manual client validation checklist (blocks B, C, D)

Everything that can be checked without a screen or a device has already been validated statically and through automation (manifest, i18n, build, tests, relay contract). This list covers what **only a person with a GUI/device** can close out.

Conventions: `<SERVER>` = the gateway's public origin over HTTPS (e.g. `https://nexus.company.com`). In local development, use your own machine's gateway (default port 18900), for Chrome/satellite only — iOS rejects `http://` outside a Debug build.

Server prerequisites (once, administrator):

- [ ] `GET <SERVER>/relay/version` returns JSON with `supported_protocol_versions: [1]`.
- [ ] `platform.toml`: `[workers] bridge_tools` includes `page` (and the satellite tools you use, e.g. `"terminal,page"`). Without `page`, the Chrome panel connects, but the agent cannot act on tabs.
- [ ] A test account with an active bot and an account language you can switch between pt/en/es.

---

## B. Chrome (remote extension)

Install:

1. [ ] `cd chrome && ./build.sh` (runs the tests), then `chrome://extensions` → Developer mode → *Load unpacked* → `chrome/dist/unpacked`. Alternative: download from `<SERVER>/downloads/chrome`.
2. [ ] Expected: no errors on the extension card (no *Errors* button); name and description in Chrome's language.

Connect:

3. [ ] Click the icon → side panel opens → **Connect** screen. Server `<SERVER>`, email and password of the test account.
4. [ ] Expected: Chrome asks for permission to access the origin; once accepted, the panel signs in. Icon badge: green `●`.
5. [ ] Deny the origin permission: expected a clear error message, with no connection.

Chat and HITL:

6. [ ] Send a message: the reply arrives streaming. Reload the panel mid-turn: the turn resumes.
7. [ ] Trigger an `ask_user` or a tool confirmation: the HITL card appears in the panel; answering continues the turn.

Page tool (requires `page` in `bridge_tools`):

8. [ ] Open any page and ask "read this page and summarize it". Expected: runs without asking (read).
9. [ ] Ask "click button X" or "type Y in field Z". Expected: orange `1` badge + *Allow/Deny* card. Deny: the agent receives `user_denied`. Allow: the action happens in the tab.
10. [ ] Password field: ask it to type into it. Expected: refusal.
11. [ ] Close the panel for more than 45 s and request an action on the page from the web: the agent receives `extension_offline`.

Language:

12. [ ] Account set to `es` → panel and context menu (right-click → "Ask Nexus…") in Spanish; account set to "follow device" → Chrome's language; unsupported language → English.

Sign out:

13. [ ] Account menu → Sign out: returns to the Connect screen; the old token now returns 401.

---

## C. iOS

Build (automated checks already passed; the device is what's missing):

1. [ ] Xcode → open `ios/Nexus.xcodeproj` → Nexus target → Signing: pick your *Team* (`project.yml` does not pin one) → run on the device (iOS 17+).
2. [ ] On the simulator, Keychain tests require ad hoc signing: `xcodebuild test -scheme Nexus -destination 'platform=iOS Simulator,name=iPhone 17 Pro' CODE_SIGN_IDENTITY="-" CODE_SIGNING_ALLOWED=YES CODE_SIGNING_REQUIRED=YES` → expected 47 tests, 0 failures. (With `CODE_SIGNING_ALLOWED=NO`, 9 Keychain assertions fail because of a limitation of the destination, not a bug.)

On the device:

3. [ ] Web → Settings → Devices → **Connect iPhone**: asks for the password; wrong → refused; correct → shows the QR (no address/code text) with a 10-minute countdown. The QR is single-use ("Generate another QR" creates a new one).
4. [ ] App: "Connect the device" screen (no email/password fields) → **Scan QR** → asks for the camera → scan the QR → signs in on its own; bot list; open a chat; a message arrives streaming; closing/reopening the app keeps the session. A used or expired QR → "Invalid or expired QR".
5. [ ] Revoke the iPhone on the web (Settings → Devices): on the next action the app returns to "Scan QR" with the notice "This device was disconnected". Offline: the app does **not** lose the pairing.
6. [ ] HITL: trigger `ask_user`/a confirmation; answer from the app.
7. [ ] Vault: open a note and an attachment.
8. [ ] Push: accept the permission after login; with the app in the background, trigger a notice (pending HITL); expected: a notification. Requires `aps-environment` and APNs credentials on the server (`POST /api/devices/push` must register the token).
9. [ ] Language: change the account language on the web (pt/en/es) and reopen the app → texts change; "follow device" → iOS language; iOS Settings → Nexus shows the permissions (camera/photos/microphone, if any) in the device's language.
10. [ ] Settings → "Sign out of this account": returns to login; token revoked on the server.

---

## D. Satellite (Tauri, macOS)

Install:

1. [ ] `cd satellite/src-tauri && cargo tauri build --bundles app` and `../scripts/make_dmg.sh` (in a session with a GUI, `--bundles dmg` also works). Install the `.dmg`/`.app` into `/Applications`.
2. [ ] First launch: if Gatekeeper blocks it (build without notarization), right-click → Open. Expected: menu bar icon (no Dock icon) and a pairing window.

Pair:

3. [ ] On the web (`<SERVER>`): Settings → Devices → **Connect this computer** (or the chat card). It must **ask for the password**; then it shows “Open the app” (10-minute, single-use invite).
4. [ ] Click **Open the app** (`nexusplatform://pair?server=…&code=…`) → the app opens asking "Pair with *host*?" — it **never pairs on its own**. Check that the host is the one for `<SERVER>`, then confirm.
5. [ ] Manual path (alternative): type the server + short code (`XXXX-XXXX`) in the app. The same code does not work a second time.
5b. [ ] Initial walkthrough: working folder (the first one is the default), confirmations, name/open at login, summary. Check that the window does not resize and that the wizard screens do not scroll. Reopen it under Settings → “Review the initial walkthrough”.
6. [ ] Expected: **Connected** state (ring + dot in the tray); the device appears on the web (device list); token stored in the Keychain (Keychain Access, service `br.com.opex.nexus-platform.satellite`).
7. [ ] Link with a host different from your server: the dialog must show that host so you can deny it.

Usage:

8. [ ] Settings: allow a test folder. In the web chat, ask "list the files in <folder>" → runs (reads do not ask for confirmation).
9. [ ] Ask "create the file test.txt in the folder" → local confirmation dialog (Allow / Always in this folder / Deny). Deny → the agent receives `rejected_by_device`.
10. [ ] Ask for a long terminal command (`sleep 120`) and click Stop on the web: the process must die on the Mac (`ps`).
11. [ ] Pending items: quit the satellite (Quit), request a local action through the chat (the agent receives `device_offline`), reopen the satellite → "Pending (N)" item and local confirmation even for the action already requested; "Deny" ends it without executing.
12. [ ] Revoke: delete the device on the web → within 60 s the satellite goes to **Not paired** and deletes the token from the Keychain.
13. [ ] Pause/Resume from the tray: paused → local actions do not run (check the behavior the agent receives and note it down).
14. [ ] Language: account set to `en`/`es` → window, tray, notification, and folder dialogs in that language; account set to "follow device" → macOS language.
15. [ ] Restart the Mac: the satellite starts on its own (LaunchAgent `--hidden`) and reconnects.

Minimum version:

16. [ ] Raise the server's `min_app_version` above the installed version: the satellite must show `upgrade_required` and the updated download link (`/api/satellite/download`).

---

## Notes from the static validation

- Satellite: the app never sends `pending_ack` with `decision: "deferred"` (only `executing`/`rejected`); the server accepts `deferred`, so "defer" is still not a path exposed in the UI. If the owner wants a "Later" button, that is a new feature (not a regression).
- iOS: non-blocking compile warnings in `BotsView.swift`, `ChatView.swift` (unreachable code after `return`, line 285) and `PartViews.swift` (actor isolation, an error in Swift 6).

### Code pairing (Chrome extension)
- [ ] Web → Settings → Devices → **Connect Chrome extension**: asks for the password again and only then shows the walkthrough and `XXXX-XXXX` with a countdown. A wrong password does not show a code.
- [ ] Click the extension icon several times in a row (including after ~1 min idle): **opens, closes, opens**.
- [ ] Extension → **Pairing code** tab → server + code → **Connect**: signs in without typing a password (the extension has no password field); Chrome asks for the origin permission once.
- [ ] Reopen Chrome: the extension comes back connected (renews using the device token).
- [ ] Web → **Revoke** the extension: within ~5 min (next renewal) or when the panel is opened, the extension shows "This computer was disconnected".
- [ ] Use the same code twice or after 10 min: error "Invalid or expired code".
- [ ] With SSO enabled: sign in to the web via SSO, generate the code, and pair (the extension does not ask for a password).
