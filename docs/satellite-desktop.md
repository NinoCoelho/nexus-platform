# Satellite: desktop control

The `desktop_observe` (screenshot + active window) and `desktop_act` (mouse and keyboard) tools are for
apps with no API, CLI, or browser route. macOS and Windows only; Linux answers `unsupported_platform`.
Own implementation (inspired by the idea behind DeskDive, no copied code).

## Who allows what
1. **Group**: `can_desktop` (default **off**, Admin → Groups → Features), in addition to `can_satellite`.
   Without the flag, the worker does not even register the tools and the gateway refuses with `403 desktop_not_enabled`.
2. **Whoever is at the computer**: the first call of a session opens the local confirmation; it holds for
   15 min (`SESSION_SECS`). It is independent of `confirm_live_mutable`. Unattended mode refuses
   (`desktop_requires_presence`). The offline queue (pending items) always asks for confirmation.
3. **Device catalog**: `desktop_observe`/`desktop_act` must be in the server's `workers.bridge_tools`
   and in the local policy (`tools`) when the device uses a command policy.

## Vision models only
The agent needs to SEE the screen. `desktop_observe`/`desktop_act` only run if the turn's model has the `vision`
tag (catalog, user `tags`, or probe); otherwise the worker answers `vision_model_required` without
touching the satellite (nothing is captured or asked of the user) and lists the configured vision models.
In **auto** routing, with `can_desktop`, a screen request ("on my screen", "click on…",
"screenshot") and the following messages of the same session become a `vision` turn. In manual mode the
model chosen by the user is respected: the agent warns them to switch. Code: `core/.../desktop_gate.py`,
`routing/auto.py` (`_DESKTOP_RE`), `worker/.../local_tools.py` (`_gate`).

## Security
- Red bar (HUD) always visible during the session, with a Stop button, **excluded from captures**.
- Stop: HUD button, tray item, or `Ctrl+Alt+Shift+Esc`. It locks every action and ends the session.
  Resume only via the tray (local) and it does **not** re-approve the session.
- The user can move the mouse or type during automation: it **keeps going**. If the pointer was
  away from where it was left (>8 px), the result carries `user_moved` so the model re-observes the screen.
  Only an explicit Stop (HUD button or Ctrl+Alt+Shift+Esc) pauses.
- Limits: 120 actions/min, `type` ≤ 2000 characters, `wait` ≤ 10 s.
- Typed text appears in the confirmation but is hidden in logs/activity; screenshots never go to logs.
- Every click/drag carries a mandatory `label` ("Send button"). Destructive labels (send,
  delete, pay, buy, confirm... in PT/EN/ES) ask for **their own local confirmation**, even
  inside the approved session. The label comes from the model: it reduces risk, it is not a guarantee.
- `key` with **Enter** or with Cmd/Ctrl/Alt + key (Cmd+Space, Alt+Tab, Cmd+Q...) also asks for its own
  confirmation; only editing shortcuts (Cmd/Ctrl + A/C/V/X/Z/Y) and navigation keys pass.
- Takeover only detects the **mouse**; keyboard typed by the user during an action is not detected.
- The `terminal` can do the same from the outside (osascript/System Events, `screencapture`, `cliclick`):
  the prompt forbids it, but anyone who wants a guarantee should deny those commands in the device's `policy.json`.

## Multiple bots and visible cursor
- Each bot appears with its **own cursor** (color + name) in transparent windows, outside captures and
  without receiving clicks; the real pointer glides along a smooth curve and the ghost follows it.
- The identity (`{id,name,color}`) goes in the dispatch body (worker → gateway, which sanitizes it and stores it
  in `args._bot`, covered by the signature). The model does not set it.
- There is only one mouse and one keyboard: actions from different bots **enter one at a time**; whoever waits more
  than 20 s gets `desktop_busy`. The approved session (15 min) and the action limit are **per bot**; Stop
  applies to all. The red bar lists the bots in control.
- Two bots in the same window/app have no solution with the queue alone: use one bot per monitor.

## Data flow
`desktop_observe` returns a JPEG (≤1280 px) in base64 to the worker, which writes it to
`vault/.desktop/<ns>.jpg` (last 5, and nothing older than 30 min; the sweep deletes `.desktop` after 1 h) and hands the agent only the `vault_path` + metadata
(`scale`, `screen`, `active_window`, `windows`: visible windows with each one's monitor). `desktop_act` uses image coordinates; the satellite converts
them to the screen (Retina/DPI) using `scale`.

## OS permissions
- macOS: Screen Recording (observe) and Accessibility (act). The app shows the state of each in
  Settings > Computer control, with a button that opens the right panel. The permission only takes effect
  after reopening the Satellite.
- Windows: no prompt; elevated windows (UIPI) do not accept input.

## Code
`satellite/src-tauri/src/tools/desktop.rs`, `hud.rs`, `dispatch.rs` (session), `gui.rs` (tray/shortcut);
`server/.../capabilities.py` (`can_desktop`), `relay.py` (enforcement); `worker/.../local_tools.py`
(`register_desktop_tools`); `core/.../agent/mode_policy.py` (mutable in plan mode).

## Away mode (approve from your phone, remotely)

To leave the agent working while you are away. It is turned on **only at the computer**
(Satellite settings → "Away mode": allowed apps + duration of 1 to 8 h). Never through the gateway:
a stolen web session cannot unlock control of the computer. It lives in memory: restarting the
satellite, Stop (HUD button, Ctrl+Alt+Shift+Esc, or the remote Stop), or the deadline turns it off.

- **Remote approval.** With the mode on, every desktop confirmation also goes to the gateway
  (`confirm_remote`) and shows up on the web (banner "Computer control request"). Approving requires the
  **account password every time**; denying does not. The first answer wins (Mac or web); with no answer in 2 min
  the request is denied. The approver sees the **whole action** (never a prefix; above 4200 characters only the
  Mac decides). Approving remotely grants, as on the Mac, a 15-min session for ordinary actions in the allowed
  apps, but **never** "Always in this session"; Enter, Cmd/Ctrl/Alt shortcuts, `type` with a line break
  (equivalent to Enter), and send/delete/pay clicks still ask for approval (with password) every time.
- **Only the apps on the list.** Before each action the satellite checks the focused app (exact name) and, for
  the mouse, that the point falls **inside the focused window**; otherwise it refuses with `app_not_allowed` (it also
  refuses if it cannot identify the window). Menu bar and Dock are out: use shortcuts.
  `scroll` also goes through the lock (without `x/y`, the current pointer position applies). `desktop_observe`
  requires an allowed app in focus and lists only allowed windows, but the capture is still the whole screen
  (other visible windows appear in the image).
- **Remote Stop.** "Stop computer control" button on the web: ends sessions and turns the mode off.
  Resume only locally.
- **Log.** Every remote decision is kept in the gateway log (`desktop_approvals`, 7 days) and the
  "Recent approvals" list shows who decided and when.

Frames (satellite→gateway): `away_state`, `confirm_remote`, `confirm_remote_done`; (gateway→satellite):
`confirm_decision`, `desktop_halt`. Limits: no phone push until APNs is
configured (the web must be open); the list applies per app, not per window or site (allowing a
browser allows everything inside it).

## Background mode (`app`, macOS only)

`desktop_observe {app}` and `desktop_act {app, ...}` act on ONE app's window **without bringing it to the front and
without touching the real mouse/keyboard** (Accessibility + per-PID events). Coordinates are pixels of the window image
returned by `observe`. These work: click/double/right-click (AXPress, with a mouse event as
fallback), `scroll`, `type`, `key`, and `set_text` (replaces the focused field and confirms by reading back).

Limits: no `drag`/`move`; shortcuts with **Cmd** and menu items do not work in an inactive app (refused with
`unsupported`); `set_text` asks for confirmation like Enter; with Stage Manager on, apps off the stage only
have a thumbnail and observe answers `window_is_thumbnail`. In Away mode the target app must be on the
list. There is no takeover lock (the user keeps using the computer).

## Point & Chat (the user points, the agent answers)

The opposite of `desktop_observe`: the **user** shows a window or UI element and asks about it. macOS first
(Windows: window level only, no element/UI Automation yet); Linux answers unsupported.

- **Start:** tray icon → *Point*, the Chat tab's **Point** button, or the hotkey `Cmd+Shift+Space` (`Ctrl+Shift+Space`).
  A crosshair overlay covers every monitor; a spotlight input sits on the monitor under the pointer.
- **Select:** hover highlights the window, or the UI element when Accessibility is granted; `Tab`/scroll up widens, `Shift+Tab`/
  scroll down narrows, click selects, `Esc` cancels. Type before, while or after pointing; `Enter` in the spotlight
  points at what is under the pointer and sends.
- **Where it goes:** the satellite popover (tray icon) is the only window: **Chat** first, then Status, Pending, Activity,
  Settings. The selection becomes a pending attachment card above the composer (× removes it) and travels with the next
  message. `@handle` sends it to that bot; without a mention it goes to the **quick chat** (below). `@` and `#`
  (vault file, same grammar as the web composer) have autocomplete.
- **Quick chat** (default recipient): a cheap, read-only LLM, not a bot. `surface: "satellite-quick"`; the core forces the
  model to the gateway policy `strategy:economy` (cheapest model the group may use; vision-capable when a capture is
  attached) and ignores any client `model`/`project_id`. Own session `Satellite quick chat` (visible in the web history,
  reused until *New conversation*), minimal prompt, tools limited to `web_search`, `web_scrape`, `vault_search`,
  `vault_read`, `ocr_image` (`core/src/platform_core/agent/context.py::QUICK_TOOLS`, enforced per session through
  `QUICK_CONTEXT`). The prompt lists the bots (handle + first persona line, max 20); the answer may end with a
  `<suggestions>` block that the satellite validates against the bot list, hides and renders as buttons. Nothing reaches a
  bot until the user clicks; the click forwards the same capture and the quick answer to that bot's thread.
- **What is sent** (read-only: the agent cannot act on the screen): a JPEG (≤ 1568 px) of the selection, plus JSON with
  app, window title and bounds, element role/label/bounds (also relative to the window), the chain of enclosing levels,
  pointer position, and the text found inside the selection (Accessibility subtree: depth 8, 400 nodes, 4000 chars, 1.5 s).
  Password fields are skipped; text goes through the secret redactor. A *window* selection captures that window's own
  pixels (not what covers it); an *element* is cropped from the monitor.
- **Limits:** only what is on screen is in the image; scrolled-out content is partial (text fields expose all their text,
  virtualized lists only their visible rows). The satellite never scrolls the user's window. For a whole web page use the
  Chrome extension.
- **Model:** requests with an image only run on a vision model (the gateway switches to one, or answers
  `vision_unavailable`). Auth is the device credential on `/api/chat/stream` (`surface: "satellite"`); the token never
  reaches the web view.
- **Dev tip:** to run a dev build next to the installed app use `NEXUS_SATELLITE_ALLOW_MULTI=1`,
  `NEXUS_SATELLITE_KEYCHAIN_SERVICE=<other>` and `NEXUS_SATELLITE_DATA_DIR=<dir>` (otherwise both share the keychain item).

## Voice call (talk to the agent)

The Chat tab has a **Talk** button: a spoken conversation with your agent, with barge-in (talk over it to interrupt).

- **Split of work.** The web view only captures the microphone (`getUserMedia` with echo cancellation, an `AudioWorklet`
  in `public/voice-worklet.js` cutting ~40 ms PCM16 frames) and plays the agent's audio. The socket and the device
  credential live in Rust (`src-tauri/src/voice.rs`, commands `voice_start`/`voice_push`/`voice_control`/`voice_stop`);
  the token never reaches the page. The CSP is unchanged (no `connect-src` for the gateway, no `blob:` worklet).
- **Path.** Rust ⇄ `wss://<gateway>/api/voice/ws` (`server/.../routes_voice.py`: auth, `can_voice`, 2 calls/user, 1 h)
  ⇄ worker `/voice/ws` (`core/.../server/routes/voice.py`) running VAD → STT → chat turn → streaming TTS
  (`core/.../voice/`). The model is whatever routing picks for the turn.
- **macOS.** `src-tauri/Info.plist` (`NSMicrophoneUsageDescription`, merged by the bundler) is mandatory: without it the
  system kills the app on first mic access. `src-tauri/Entitlements.plist` (`com.apple.security.device.audio-input`) is
  needed because the Developer ID build uses the hardened runtime. The first call shows the system permission prompt.
- **Test.** `npm test` (state/PCM rules), `cargo test --lib voice`; the real thing needs a paired satellite, a worker
  with Piper and a transcription backend, and a human with a microphone (use headphones while tuning).
- **Not covered yet:** streaming STT (each utterance is transcribed whole after the pause), a tuned VAD threshold, and
  keeping the call alive when the tray popover is hidden (verify on a real Mac).
