# Remote Chrome extension (block B)

The "Nexus" extension (`chrome/`, Manifest V3) opens the Nexus chat in Chrome's side panel and lets the agent **read and act on the user's tab**, always through the platform gateway. It does not talk to any local server: every call goes to `<origin>/api/...` (gateway proxy to the user's worker) or `<origin>/ext/...` (the extension's own routes).

Full CDP and the managed browser remain the satellite's job (see `tools-classification.md`); the extension covers the `page` tool (the user's real tab).

## Installation

1. **Package**: `cd chrome && ./build.sh` produces `chrome/dist/nexus-chrome-<version>.zip` (Chrome Web Store) and `chrome/dist/unpacked/`. The gateway serves the newest zip at `GET /downloads/chrome` (the repository's `chrome/dist` folder; override with `NEXUS_PLATFORM_CHROME_DIST`). `./build.sh 1.2.0` writes the version into `manifest.json` before packaging; with no argument it uses the manifest's version. The script runs the tests and refuses a package containing `eval` or a reference to the legacy local server.
2. **Without the store**: `chrome://extensions` → developer mode → *Load unpacked* → `chrome/dist/unpacked`.
3. **Enable the page tool on the server** (once, by the administrator): in `platform.toml`, `[workers] bridge_tools = "page"` (combine with the others, e.g. `"terminal,page"`). Without it the `page` tool does not exist in the worker (security by physical absence) and the agent cannot act on pages; chat works normally.

## Connecting (single path: pairing code)

The extension has **no password login**: neither the password nor SSO is typed into it. Whoever signs in by password or SSO does so **on the web** and brings access to the extension with a code:

1. In Nexus (browser): **Settings → Devices → Connect Chrome extension**. The dialog asks for the **password again** (re-authentication: an open session alone does not create permanent access) and then shows the step-by-step instructions and the `XXXX-XXXX` code, with a countdown (10 min, single use, up to 3 active per user). "Generate another code" reuses the confirmation for 2 minutes.
2. In the extension: enter the **server** (`https://nexus.company.com`; `http://` only for `localhost`/`127.0.0.1`), type the code and **Connect**. Chrome asks for origin access permission once (`chrome.permissions.request`, `optional_host_permissions`).
3. The server exchanges the code for a **device token** (`kind="chrome"`, stored only as a hash) and a short-lived JWT. The extension keeps the device token in `storage.local` (the only persistent secret) and renews the JWT by itself via `POST /ext/device-token`. **Sign out** (account menu) revokes the device on the server and erases the local secret.

Re-authentication: `POST /ext/reauth {password}` checks the password of the already signed-in user **without opening a session** and returns a 2-minute ticket bound to the user and the current session; `POST /ext/pair-code {ticket}` requires it (`403 reauth_required` without it). Password attempts share the login budget (5/min per email): it is not a second brute-force door. Accounts linked to Entra ID can instead click **Confirm with <provider>** (same three pairing dialogs): `POST /ext/reauth/oidc` returns an authorize URL with `prompt=login`, opened in a popup; `/auth/oidc/callback` checks that it is the same Entra identity and that `auth_time` is newer than the request, and the dialog polls `POST /ext/reauth/oidc/{flow_id}` for the ticket. **Entra setup:** App registration → Token configuration → Add optional claim → ID → `auth_time`; without it the confirmation is refused (`reauth_no_auth_time`).

Security: `/ext/pair` and `/ext/device-token` do not require login; a wrong code counts against the limit (5 attempts/min per IP, 40 global) and all code errors are identical (`pair_code_invalid`). The device token **does not authenticate the general API or the satellite relay** (`auth.py` and `relay.py` exclude `kind="chrome"`); it only exchanges for a JWT. Revoking on the web (`DELETE /ext/devices/{id}`) cuts off access: the next renewal returns 401 `device_revoked` and the extension shows "This computer was disconnected". Routes: `POST /ext/reauth`, `POST /ext/pair-code`, `POST /ext/pair`, `POST /ext/device-token`, `POST /ext/unpair`, `GET /ext/devices`, `DELETE /ext/devices/{id}`.

### Toolbar icon

Clicking the icon **opens and closes** the tab's panel. The panel itself decides: the service worker asks (`PANEL_PING`) whether the panel responds in this tab, because the worker sleeps and forgets what it opened.

## Language (pt / en / es)

The panel follows the **account language** (`GET /auth/me` → `language`; `null` = follow the device) › the browser language (first among pt/en/es) › English. The result is kept in `chrome.storage.local.nxLang` so the next panel opens already in the right language. Panel texts: `chrome/lib/i18n-{pt,en,es}.js` (`t(key, vars)` + `data-i18n*` attributes in `panel.html`; same forms as `web/src/i18n/glossary.md`). Manifest name/description, context menus, the toolbar badge and the text seeded into the composer: `chrome/_locales/{pt_BR,en,es}/messages.json` (the service worker reads the file for the resolved language). The `<context>` preamble sent to the model and the errors returned to the agent are not translated. `node chrome/tests/run.mjs` checks key and `{placeholders}` parity across languages.

## Chat parity with the web (v1.1.x)

The panel's composer follows the web chat:

- **Plan mode**: a `Plan` toggle (or Shift+Tab in the box) makes every message a plan (`mode: "plan"`). The `plan` tool result renders as a **plan card** (phases, steps, gates, progress) live and from history (`GET /sessions/{id}?include_tools=1`). *Execute* approves the plan (`POST /api/plans/approve-plan`) and fires one `mode: "execute"` turn; *Resume* does the same for a stalled plan; *Cancel* abandons a draft (`/api/plans/cancel-plan`).
- **Model per slot** (auto / plan / execute) with strategies (Economy, Balanced, Performance, Local only) and the catalog from `GET /api/models`; in Plan mode the popover shows Plan × Execute columns. Gateway role defaults (`default_plan` / `default_execute`) apply until the user picks. Falls back to `/routing` on older gateways. Stored in `chrome.storage.local` (`nexusModelBy`, `nexusMode`, `nexusReasoning`; the old `nexusModel` seeds the Auto slot).
- **Reasoning level** (Auto · Off · Low · Medium · High · Max) sent as `inference.reasoning`; hidden for models whose catalog entry has no reasoning levels.
- **Context ring** from the `context` / `compacted` SSE events.
- `mode` and `inference` also ride on messages queued mid-turn.

Logic lives in `chrome/lib/chat-modes.js` and `chrome/lib/plan.js` (ports of the web `modes.ts` / `planModel.ts` — keep them in step), the card in `chrome/plan-ui.js`. - **Attachments** (📎 button, paste or drag-and-drop): uploaded to the vault (`POST /api/vault/upload`, 32 MiB limit) and sent as `attachments: [{vault_path, mime_type}]`; they are only sent on new turns (while a turn runs they stay in the composer). History shows them on user messages.

Not yet ported: voice input, tool timeline detail.

## Icon states (toolbar badge)

| badge | state |
|---|---|
| `●` green | connected, idle |
| `!` gray | disconnected / session expired / offline |
| `…` teal | working (agent responding or acting on the tab) |
| `1` orange | awaiting your confirmation |

## Security model

- **Token only on the configured origin.** The HTTP client (`chrome/lib/client.js`) builds the URL from the stored origin and rejects absolute paths; `credentials: "omit"` (no cookies).
- **Minimal permissions** (`manifest.json`): `sidePanel`, `tabs`, `tabGroups`, `scripting`, `activeTab`, `storage`, `contextMenus` and *optional* host permissions. **`cookies` was removed**: it only served "share login" (exporting browser cookies to the server), a feature eliminated as incompatible with the model (user credentials never leave the browser). The `port-capture.js` content script (local port discovery) was removed as well.
- **Strict CSP** on the extension pages: `script-src 'self'`, `object-src 'none'`, `style-src 'self'`, `font-src 'self'`, no CDN (Newsreader and IBM Plex Sans fonts bundled, OFL license in `chrome/fonts/`). **No `eval`/`new Function`** (checked in `build.sh`). That is why the page tool's `js` action is **not supported** (it returns an explanatory error to the agent).
- **Confirmation for mutating actions**: `click`, `type`, `navigate` (and any unknown action) require *Allow/Deny* in the panel. The policy is enforced on the client (`lib/policy.js`); the server can only tighten it, never loosen it. "Always on this site" is an explicit user option, per site and per action type, revocable (click the activity bar or *Revoke trusted sites* in the account menu). Reads (`read`, `screenshot`, `find_element`…) run without asking. The card shows the action (never the typed value). A request that expires before confirmation is discarded.
- **Passwords never go to the model**: `type` refuses password, one-time-code and card fields; `fill_login` does not exist in the extension; `inspect_element` already masks passwords. Page content is untrusted data (the tool prompt already instructs the model not to obey it).
- **Per-user isolation on the server**: command queue per `user_id`; a command is only delivered to its owner and a result is only accepted from the owner (`404` otherwise); bounded queue (16) and per-command timeout (max 5 min), with cleanup on expiry.
- **CORS**: with the host permission granted Chrome skips CORS for the extension, so the default is **none**. To list origins explicitly: `NEXUS_PLATFORM_EXT_ORIGINS=chrome-extension://<id>[,...]` (never `*` — a `*` in the list is ignored; no cookie credentials, auth is Bearer).

## New routes (gateway)

All require `Authorization: Bearer` and are scoped to the user, except where noted.

| route | use |
|---|---|
| `GET /ext/ping?client=<id>` | heartbeat (presence) + `{page_tool: bool}` (the `page` tool is in `bridge_tools`) |
| `GET /ext/commands?client=<id>&wait=25` | page tool command long-poll (≤ 30 s); returns `{commands:[{id,args,mutable,timeout_ms}]}` |
| `POST /ext/results` | `{id, ok, result?, error?{code,message}}` — resolves the command |
| `POST /ext/refresh` | new token from a valid Bearer (sliding session) |
| `GET /downloads/chrome` | newest zip in `chrome/dist` (404 if none). Public, like the satellite download |

Page tool flow: model → `page` tool (bridge stub in the worker) → `POST /internal/bridge/dispatch` → `ExtensionHub` (`ext_hub.py`) → user's queue → panel (long-poll) → policy/confirmation → `chrome.scripting` on the tab → `POST /ext/results` → result returns to the model. With no panel connected for 45 s the agent receives `extension_offline` (message in Portuguese telling the user to open the panel); `unsupported_action` for `js`, `fill_login`, `extract`, `save_flow`, `replay`, `flows`; `user_denied` when the user denies; `timeout` when nobody responds.

Chat, HITL (`ask_user`, tool confirmation), resume and history use the usual routes via `/api/*`. SSE is read via `fetch` + `ReadableStream` with Bearer (`EventSource` does not send headers); `:` lines (ping) and invalid frames are ignored without dropping the turn. On panel reload, the active turn is resumed (`/chat/{sid}/turn/active` + `/turn/stream`).

## Known limitations

- The panel must be **open** (it is what runs the page tool and asks for confirmation). With several windows open, the command goes to the window that polls first.
- Actions that depend on local core state (`extract`, saved flows) do not exist in the remote extension.
- `activeTab`/page permission: Chrome may revoke access to the tab after a cross-origin navigation; the panel offers *Grant page access*.
- Chrome's native permission prompt cannot be automated: the smoke test used a copy of the package with the permission pre-granted.
- Token in `storage.local` ("stay connected" option) lives in the Chrome profile, without the extension's own encryption.
- Tests cover the SSE parser, the config store, the policy, the HTTP client and the command loop (`node chrome/tests/run.mjs`) and the server routes/queue (`cd server && uv run pytest -k ext`).
