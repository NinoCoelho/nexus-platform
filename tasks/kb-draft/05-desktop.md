## desktop control overview requirements and errors (desktop_observe desktop_act)

`desktop_observe` (screenshot + active window) and `desktop_act` (mouse and keyboard) let the agent drive a
macOS or Windows computer that has the Satellite app paired. They are the LAST RESORT: use only for apps with no
API, CLI, or browser route. Try `terminal`, `filesystem`, `http_call`, and `browser` first.

### Requirements (all must hold)
- Group flag `can_desktop` (default OFF; Admin -> Groups -> Features) in addition to `can_satellite`.
  Without it the worker does not register the tools and the gateway answers `403 desktop_not_enabled`.
- `desktop_observe` and `desktop_act` listed in the server's `workers.bridge_tools` (device catalog), and in the
  device's local policy `tools` if the device uses a command policy.
- A vision-capable model for the turn. The gateway exports `NEXUS_LLM_VISION_MODELS` (models whose table flag
  `vision` is set); manual model choice must be in that list, `auto` routing needs at least one vision model.
  In auto routing, a screen request ("on my screen", "click on...") and later messages of the same session
  are routed to a vision model. In manual mode the user's model is respected and the agent must ask them to switch.
- macOS or Windows target. Linux answers `unsupported_platform`.
- Someone at the computer to approve (or Away mode, see its section). Optional `target` picks the machine.

### Errors
| code | meaning / what to do |
|---|---|
| `desktop_not_enabled` (403) | group lacks `can_desktop`; ask an admin |
| `vision_model_required` | current model cannot see images; nothing captured; tell user to switch chat model or enable auto routing; do not work around |
| `desktop_requires_presence` | device is in unattended mode; refuses (use Away mode instead) |
| `desktop_busy` | another bot held the single mouse/keyboard for >20 s; retry later |
| `halted` | user pressed Stop; stop and tell the user, never retry |
| `user_moved` (flag in result) | pointer was >8 px from where it was left; observe again before next action |
| `window_is_thumbnail` | background mode, Stage Manager: app is off-stage; bring it on stage |
| `app_not_allowed` | Away mode: focused app not on allowlist, or point outside focused window |
| `unsupported_platform` | Linux |
| `unsupported` | background mode: Cmd shortcut / drag / move not possible |

Keywords: desktop control, desktop_observe, desktop_act, computer use, satellite screen, can_desktop, can_satellite, bridge_tools, vision model, NEXUS_LLM_VISION_MODELS, unsupported_platform, desktop_not_enabled, vision_model_required, desktop_busy, halted, controle do desktop, controle do computador, tela, modelo com visão, último recurso, erro, grupo, recurso desativado

## how the agent should drive desktop_observe and desktop_act (rules and limits)

Prompt rules the agent must follow (they come from the system prompt and the tool descriptions):
- Observe after EVERY action. Call `desktop_observe` again before the next `desktop_act`; if the screen is not
  what you expect, stop and ask the user.
- Coordinates `x,y` are pixels of the LAST observe image; the satellite converts them to the real screen
  (Retina/DPI) using the returned `scale`. Image is JPEG <=1280 px.
- Use `windows` from observe (app, title, `display` index, bounds) to pick `display` (0-based) instead of
  capturing every monitor.
- Every click/double_click/right_click/drag REQUIRES `label` saying what it hits ("Send button"). Labels
  with send/delete/pay/buy/confirm (PT/EN/ES) ask the user for their own confirmation again, even in an
  approved session. The label comes from the model: it lowers risk, it is not a guarantee.
- `key` with Enter, or Cmd/Ctrl/Alt + key (Cmd+Space, Alt+Tab, Cmd+Q) asks again; editing shortcuts
  (Cmd/Ctrl + A/C/V/X/Z/Y) and navigation keys pass. A `type` containing a line break counts as Enter.
- Never type secrets (passwords, tokens, card numbers) you were not explicitly given for this task.
- Use ONLY these tools to see and drive the UI. `open -a <App>` to launch an app is fine. NEVER script
  around them: osascript/System Events, `screencapture`, `cliclick`, PyObjC/Quartz, AutoHotkey. That skips the
  red bar, Stop button, and approval.
- On `halted` or a user refusal: stop and tell the user; never retry or work around.
- One action per call.

### Actions and limits
- Actions: `click`, `double_click`, `right_click`, `move` (x,y); `drag` (x,y -> to_x,to_y); `scroll`
  (dy/dx lines, optional x,y); `type` (text); `key` (e.g. `enter`, `cmd+c`, `ctrl+shift+t`); `wait` (ms);
  `set_text` (background mode only).
- Max 120 actions per minute per bot; `type` <= 2000 characters; `wait` <= 10000 ms.
- Typed text is shown in the confirmation prompt but hidden in logs/activity.
- Plan mode: desktop tools count as mutable (blocked/asked as other writes).  (unverified detail: see mode_policy.py)

Keywords: desktop_act actions, click, drag, scroll, type, key, wait, label required, destructive click confirmation, observe after every action, rate limit 120 per minute, secrets, osascript forbidden, screencapture, open -a, como usar desktop_act, rótulo obrigatório, clique destrutivo, enviar, apagar, pagar, limites, nunca digitar senha

## desktop control user safety approval HUD stop and takeover

What the person at the computer controls:
- First call of a session opens a local approval popup on the computer. Approval is valid 15 min
  (`SESSION_SECS`); the popup also offers "Sempre nesta sessao" (always for this session). Independent of
  `confirm_live_mutable`. The offline queue (pending items) always asks.
- Red bar (HUD) is visible during the whole session, with a Stop button, and is excluded from screenshots.
  It lists the bots currently in control.
- Stop: HUD button, tray item, or `Ctrl+Alt+Shift+Esc`. It blocks every action and ends the session (all bots).
  Resume ONLY from the tray (local); resuming does not re-approve the session (next call asks again).
- Takeover semantics: the user can move the mouse or type while the agent works and automation KEEPS GOING.
  If the pointer is >8 px from where the agent left it, the result carries `user_moved` and the agent must
  observe again. Only explicit Stop pauses. Only the mouse is detected; user keyboard input is not.
- Typed text appears in the confirmation but is hidden in logs; screenshots never go to logs.

### Multiple bots
- Each bot gets its own ghost cursor (color + name) in transparent windows that are excluded from captures
  and do not receive clicks. The real pointer glides along a smooth curve and the ghost follows.
- Bot identity `{id,name,color}` is set by worker -> gateway (stored in `args._bot`, signed); the model cannot set it.
- One mouse and one keyboard: actions from different bots enter an exclusive queue one at a time; waiting
  >20 s gives `desktop_busy`. The 15-min session and the 120/min limit are per bot; Stop applies to all.
- Two bots in the same app/window have no safe solution: use one bot per monitor.
- The `terminal` could bypass all this from outside (osascript, screencapture, cliclick). The prompt forbids it;
  for a hard guarantee the owner should deny those commands in the device `policy.json`.

Keywords: desktop safety, approval popup, 15 minutes, Sempre nesta sessão, HUD, red bar, Stop button, tray, Ctrl+Alt+Shift+Esc, emergency stop, resume from tray, takeover, user_moved, ghost cursor, multiple bots, desktop_busy, segurança, aprovação local, barra vermelha, parada de emergência, retomar, cursor fantasma, fila de entrada

## away mode modo ausente (approve desktop actions from the phone)

Lets the agent keep working on the computer while the owner is away; the owner approves from the web/phone.
- Enabled ONLY at the computer: Satellite settings -> "Away mode" (Modo ausente): choose allowed apps and a
  duration of 1 to 8 h. Never enabled through the gateway, so a stolen web session cannot unlock the machine.
  State lives in memory: satellite restart, Stop (HUD, Ctrl+Alt+Shift+Esc, or remote Stop), or the deadline
  turns it off.
- Remote approval: with the mode on, each desktop confirmation also goes to the gateway (`confirm_remote`) and
  shows as a web banner "Computer control request". Approving requires the ACCOUNT PASSWORD every time; denying
  does not. First answer wins (Mac or web). No answer in 2 min = denied. The approver sees the whole action
  (above 4200 chars only the Mac can decide).
- Remote approval grants a 15-min session for ordinary actions in allowed apps, never "Always in this session".
  Enter, Cmd/Ctrl/Alt shortcuts, `type` with line break, and send/delete/pay clicks ask (with password) each time.
- Allowlist: before each action the satellite checks the focused app (exact name) and that mouse points lie
  inside the focused window; otherwise `app_not_allowed` (also if the window cannot be identified). Menu bar and
  Dock are out: use shortcuts. `scroll` is also gated. `desktop_observe` needs an allowed app focused and lists
  only allowed windows, but the capture is the whole screen.
- Remote Stop: "Stop computer control" button on the web ends sessions and turns the mode off; resume only locally.
- Log: each remote decision is kept 7 days in the gateway (`desktop_approvals`), shown in "Recent approvals".
- Limits: no phone push until APNs is configured (web page must be open); allowlist is per app, not per
  window or site (allowing a browser allows everything inside it). Unattended mode (not Away) refuses desktop.

Keywords: away mode, modo ausente, remote approval, approve from phone, account password, app allowlist, confirm_remote, desktop_halt, app_not_allowed, remote stop, desktop_approvals, 7 days log, 2 minute expiry, aprovar pelo celular, senha da conta, lista de apps, parada remota

## desktop background mode (app parameter, macOS only)

`desktop_observe {app}` and `desktop_act {app, ...}` operate on ONE app's window without bringing it to the front
and without touching the real mouse/keyboard (Accessibility + per-PID events). The user keeps using the computer;
there is no takeover lock and no ghost cursor movement of the real pointer.
- `app` is the app name from `windows` in observe (e.g. "TextEdit"). Coordinates are pixels of the window image
  returned by `desktop_observe {app}`.
- Works: click/double_click/right_click (AXPress, mouse event as fallback), `scroll`, `type`, `key`, wait,
  and `set_text` (replaces the whole text of the focused field and confirms by reading it back).
- Does NOT work: `drag`, `move`; shortcuts with Cmd and menu items in an inactive app (refused `unsupported`).
- `set_text` asks for confirmation like Enter.
- Stage Manager on: apps off the stage only have a thumbnail; observe answers `window_is_thumbnail`.
- Away mode: the target app must be on the allowlist.
- Not available on Windows or Linux.

Keywords: background mode, app parameter, segundo plano, set_text, AXPress, window_is_thumbnail, Stage Manager, macOS only, unsupported, per-PID events, sem mexer no mouse, modo background

## desktop screenshots retention and privacy

- `desktop_observe` returns a JPEG (<=1280 px) base64 to the worker, which writes it to the vault at
  `vault/.desktop/<ns>.jpg` and returns to the agent only `image.vault_path`, `width`/`height`, `scale`,
  `screen`, `active_window`, `windows`. The image is not inlined in the tool result text; tool screenshots are
  made visible to the (vision) model.
- Retention: worker keeps only the last 5 files (`_DESKTOP_KEEP`) and deletes any older than 30 min
  (`_DESKTOP_MAX_AGE_S`) since they may contain secrets; the periodic sweep removes `.desktop` after 1 h.
- Screenshots never go to logs or the activity feed. Typed text is hidden in logs.
- Capture includes all visible windows on the display (also in Away mode, where only the lookup list is filtered).
  The HUD and ghost cursors are excluded from captures.
- Do not tell the user the screenshot is permanent; it is temporary. Copy anything needed elsewhere.

Keywords: screenshot retention, vault/.desktop, last 5 screenshots, 30 minutes, sweep, privacy, logs, vault_path, scale, capturas de tela, retenção, privacidade, limpeza, imagem temporária

## desktop permissions macOS Windows and troubleshooting

### Permissions
- macOS: Screen Recording (for observe) and Accessibility (for act, background mode). Satellite shows the state
  of each in Settings -> Computer control, with a button that opens the right System Settings panel.
  The permission only takes effect AFTER reopening the Satellite app.
- Windows: no permission prompt. Elevated (admin) windows reject input (UIPI). DPI is handled per monitor.

### Troubleshooting
| symptom | cause / fix |
|---|---|
| tool not offered to agent | group lacks `can_desktop`/`can_satellite`, or tools missing from `workers.bridge_tools` / device policy |
| `vision_model_required` | switch chat model to a vision one (or auto routing); check `NEXUS_LLM_VISION_MODELS`/model `vision` flag |
| black/empty screenshot or observe fails on macOS | Screen Recording not granted; grant, then reopen Satellite |
| clicks/keys do nothing on macOS | Accessibility not granted; grant, then reopen Satellite |
| nothing happens on Windows with an admin app | UIPI; run Satellite elevated or use another route |
| `desktop_requires_presence` | device in unattended mode; use Away mode or disable unattended |
| `halted` | user pressed Stop; resume from tray, then new approval |
| `desktop_busy` | other bot using input; wait or use one bot per monitor |
| `unsupported_platform` | Linux device; pick another `target` |
| popup never answered | local approval pending on the computer; in Away mode approve on the web (2 min timeout) |

### Known fixes (git log, Dec 2026)
- Moving mouse/keyboard no longer pauses desktop; only explicit Stop does.
- Keyboard input runs on the main thread (macOS TSM aborted the app otherwise).
- Mandatory click `label`; false positives on destructive labels fixed; mouse-queue cancellation fixed.
- Host desktop tools always advertised; vision decided by the gateway flag (not the core catalog).
- "Sempre nesta sessao" added to the popup; `app` background parameter (macOS) added.
- CI builds/tests satellite with GUI on macOS and Windows; per-monitor DPI on Windows.

Keywords: macOS permissions, Accessibility, Screen Recording, reopen Satellite, Windows UIPI, troubleshooting, desktop not working, black screenshot, permissões, acessibilidade, gravação de tela, reabrir app, solução de problemas, correções
