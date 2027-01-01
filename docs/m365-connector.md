# Microsoft 365 connector (mail, calendar, SharePoint — as the user)

Lets the agent read and, with the user's approval, change the signed-in user's **Outlook mail,
Outlook calendar and SharePoint/OneDrive files**. It is per user (delegated OAuth): the agent can
only reach what that user can already open in Microsoft 365.

> **Verification status.** Everything was tested with a **fake** IdP and Graph
> (`httpx.MockTransport`, `server/tests/test_m365*.py`). No real tenant was used: real consent
> screens, claim/scope formats, throttling and SharePoint behavior are **not verified**. Run the
> checklist in section 6 on the first real tenant.

This is separate from the app-only SharePoint **knowledge-base sync** (`[sharepoint]`,
`docs/enterprise-identity-kb.md`), which is unchanged.

## 1. Architecture

```
agent → tool m365_* (worker) → POST /internal/m365/<op> (gateway, instance token)
      → delegated Graph client (encrypted refresh token) → graph.microsoft.com
```

| Piece | Where |
|---|---|
| Config `[m365]` (+ Admin override) | `server/.../enterprise_config.py` (`M365Config`), `enterprise.py` (`m365_config`) |
| OAuth (code + PKCE), token custody | `server/.../m365.py`; tables `m365_tokens`, `m365_states` in `enterprise_store.py` |
| Operations (read / write allowlists) | `server/.../m365_ops.py` (`READ_OPS`, `WRITE_OPS`) |
| Routes `/m365/*`, `/admin/m365*`, `/internal/m365/{op}` | `server/.../routes_m365.py` |
| Agent tools | `worker/.../m365_tools.py` (`m365_mail`, `m365_calendar`, `m365_sharepoint`) |
| Approval card | `core/.../connections/openapi_adapter.py::request_approval` |
| Web | `web/src/components/settings/sections/M365Section.tsx` (user), `components/admin/M365Section.tsx` (admin), group flag in `GroupDialog.tsx` |

Security rules: tokens live only on the gateway (refresh token Fernet-encrypted, access token in
memory) and are deleted when the user disconnects, is disabled/offboarded, or is deleted. The
client secret is an org credential (write-only). Model-supplied ids are always URL-quoted. Graph
error bodies are never forwarded. Mail/document text is data: the tools remind the model not to
follow instructions found in it.

## 2. Register the app in Entra ID

You can reuse the login app or create a dedicated one (**single tenant**).

1. *App registrations* → *New registration*. Redirect URI (**Web**): `https://<gateway-host>/m365/callback`
   (the exact "Redirect URI" shown in Admin → Microsoft 365; set it explicitly behind a reverse proxy).
2. *Certificates & secrets* → new client secret (paste it in Admin; it is never shown again).
3. *API permissions* → Microsoft Graph → **Delegated**:
   - Read: `offline_access`, `User.Read`, `Mail.Read`, `Calendars.Read`, `Files.Read.All`, `Sites.Read.All`.
   - Write (only if you enable writing): `Mail.ReadWrite`, `Mail.Send`, `Calendars.ReadWrite`, `Files.ReadWrite.All`.
   - **Pack `tasks`**: `Tasks.Read`, `User.ReadBasic.All` (assignees by e-mail; users connected before this scope was added must reconnect), `Tasks.ReadWrite` (writing). **Pack `people`**: `People.Read`, `User.ReadBasic.All`, `Calendars.Read.Shared`. **Pack `meetings`**: `OnlineMeetings.Read`, `OnlineMeetingTranscript.Read.All` (**tenant-admin consent**). **Pack `mailbox`**: `MailboxSettings.Read`, `MailboxSettings.ReadWrite` (writing); covers auto-reply and inbox rules. **Pack `shared_mail`**: `Mail.Read.Shared`, and with writing `Mail.ReadWrite.Shared`, `Mail.Send.Shared`; see [Shared mailboxes](#shared-mailboxes).
   - **Pack `lists`** (optional): write scope `Sites.ReadWrite.All` (SharePoint Lists create/update; reading lists needs nothing new).
   - **Pack `teams`** (optional, Admin → Microsoft 365 → Features): `Chat.Read`, `ChannelMessage.Read.All`,
     `Team.ReadBasic.All`, `Channel.ReadBasic.All`; with writing also `ChatMessage.Send`, `ChannelMessage.Send`,
     `Chat.Create` (opens a 1:1 chat for `send_direct`). **Upgrading with this pack already on:** add `Chat.Create` to the
     app registration (and grant it, if your tenant blocks user consent) BEFORE updating, or new sign-ins may fail; existing
     connections keep working, but `send_direct` answers `write_not_granted` until the user reconnects.
     `ChannelMessage.Read.All` **requires tenant-admin consent**: grant it BEFORE enabling the pack, otherwise
     every user's sign-in fails. Enabling a pack changes the requested scopes, so users must *Reconnect*.
4. Grant admin consent (or let users consent, if your tenant allows it).

## 3. Enable it

1. Admin → Company → **Microsoft 365**: tenant, client ID, secret, save, then **Check configuration**
   (tenant, secret and token). Tick *Enabled*. Tick *Allow writing* only if wanted.
2. Admin → Groups → Features: enable **Microsoft 365** for the groups that may use it (default off;
   masters always can).
3. Each user: Settings → **Microsoft 365** → *Connect*, signs in at Microsoft, comes back connected.
   If writing is enabled **after** a user connected, they must press *Reconnect* to grant the extra scopes.

`platform.toml` equivalent: `[m365] enabled, tenant, client_id, client_secret_credential = "m365-client-secret",
redirect_uri, allow_write, max_attachment_mb, packs = ["teams", "lists", "tasks", "people", "meetings", "mailbox", "shared_mail"]`.

## 4. What the agent can do

| Tool | Read | Write (asks the user first) |
|---|---|---|
| `m365_mail` | `search` (text, `folder` = inbox/sent/drafts/trash/archive/junk/outbox or any folder id, since, unread), `folders`, `read` (text body ≤ 24k chars, attachment metadata), `attachment` (pdf/docx/xlsx/pptx/txt/csv → text) | `draft` (saved to Drafts, nothing sent), `send` (new or reply/reply-all; max 50 recipients), `forward`; organise in batches of ≤ 50 with ONE card (`mark_read`, `flag` with optional follow-up `start`/`due` (no pop-up reminder on e-mail), `importance`, `categorize`, `move`, `delete` → Deleted Items); `create_folder`; pack `mailbox`: `auto_reply` (card warns about external audience), `rules`, `create_rule`, `delete_rule` (rules never forward, redirect, delete or move to Deleted Items/Junk) |
| `m365_tasks` (pack `tasks`) | `todo_lists`, `todo_tasks`, `plans`, `plan_tasks`, `plan_buckets`, `plan_task` (assignees, description, checklist) | `todo_create`, `todo_update`, `plan_create`, `plan_update` (title, dates, priority, progress, bucket, assignees), `plan_details_update` (description, checklist), `plan_complete`. Basic plans only: Graph does not expose premium plans |
| `m365_people` (pack `people`) | `find` (name → e-mail), `search` (mail + files) | — |
| `m365_meetings` (pack `meetings`) | `list` (online meetings), `transcript` (paged text) | — |
| `m365_teams` (pack `teams`) | `chats`, `messages`, `teams`, `channels`, `channel_messages` | `send_chat`, `send_direct` (`to` = one e-mail in the organization; opens the 1:1 chat if needed; no guests/external), `send_channel` (optional `subject`); plain text or `format=markdown`, ≤ 28k chars |
| `m365_calendar` | `list` (start/end, timezone), `get` | `create` (attendees get invitations; `online_meeting` adds a Teams link), `update`, `delete` (attendees notified), `respond` (accept/decline/tentative; organizer notified); pack `people`: `find_times`, `free_busy` (no titles) |
| `m365_sharepoint` | `search`, `list` (sites → libraries → items; `drive_id="me"` = personal OneDrive), `read` (pdf/docx/xlsx/pptx/md/txt/csv → text), `info`, `permissions`, `versions`; pack `lists`: `lists`, `list_items` (OData `filter`), `list_item` | `upload` (text ≤ 25 MB, session above 4 MB; never overwrites unless `overwrite`), `mkdir`, `rename`, `move`, `copy` (never overwrite), `delete` (recycle bin only), `share_link` (view/edit; organization scope by default, `anonymous` flagged in the card); pack `lists`: `item_create`, `item_update` |
| `m365_excel` | `sheets`, `read` (range ≤ 2000 cells) | `write` (card shows current → new; formulas refused), `add_rows` (Excel table) |

Formatted text: `format=markdown` on Teams sends, mail draft/send/reply/forward, auto-reply and event
bodies sends HTML (`rich_text.py`: raw HTML escaped, only http/https/mailto links, no images). The default
`text` is unchanged. A formatted reply/forward is `createReply`/`createReplyAll`/`createForward` → `PATCH`
(our HTML above the quoted history) → `send`, so it also needs `Mail.ReadWrite`.

Approval: **every** write (drafts included) shows a Yes/No card built from the exact arguments that will be
sent (Bcc included; for update/delete the current event, for forward the original mail, for Teams the chat members or team + channel). No approval channel (e.g. an unattended
run), "No" or a timeout means **not executed**. The gateway additionally requires the admin's
`allow_write` and that the user consented to the matching scope (`write_disabled` /
`write_not_granted`, HTTP 403) and, for pack ops, that the admin enabled the pack (`pack_disabled`). Honest limit: the approval itself is enforced in the worker's tool
code; the gateway cannot prove a human clicked.

**Skipping the card.** YOLO (chat or scheduled agents, per the group's `can_yolo_*`) and the chat's
"yes to all (30 min)" button approve without a card. A workflow run never shows one: its writes run when YOLO
for scheduled agents is on or the workflow has "Automatic execution", else the step fails at once.

### Shared mailboxes

Pack `shared_mail`. `m365_mail` takes an optional `mailbox` (the shared address): search, folders, read, attachment, draft, send/reply, forward, mark_read, flag, importance, categorize, move, delete and create_folder act on that mailbox; without it, on the user's own. Auto-reply and inbox rules are refused with `mailbox_unsupported`, never applied to the user's own mailbox instead.

- Access is Exchange's: **Full Access** to read and organise; **Send As** or **Send on Behalf** as well to send.
- After enabling the pack, each user connects again (else `shared_not_granted`).
- Approval cards start with `Caixa compartilhada: <address>`.
- `mail.received` and `mail.sent` triggers accept `mailbox`. Each mailbox has its own cursor (first pass records "now"), and a trigger only matches events of its own mailbox.

### Workflow triggers

A workflow can start from Microsoft 365 (`triggers: [{type: m365, event: ...}]`):

| `event` | Config | Fires when |
|---|---|---|
| `mail.received` | optional `from`, `subject` (globs, case-insensitive), `importance` (`low`/`normal`/`high`), `has_attachments` | a new message lands in the Inbox |
| `calendar.upcoming` | `minutes_before` (1-1440, default 10) | a non-cancelled, non-all-day event is at most that far from starting |
| `mail.sent` | optional `to`, `subject` (globs), `has_attachments` | a message appears in Sent Items (also the agent's own approved sends: **filter, or a workflow that sends mail can loop**) |
| `teams.message` | `chat_id` **or** `team_id` + `channel_id` (required); optional `from` (glob on sender name), `mentions_me`, `include_own` | a new message in that ONE chat/channel; needs pack `teams`; the user's own messages are ignored unless `include_own` |
| `file.changed` | `drive_id` (required; `me` = OneDrive); optional `kind` (`created`/`modified`/`deleted`), `folder` (path inside the library, subfolders included, e.g. `Contracts/2026`), `name` (glob), `include_own` | a file in that library was created, changed or deleted (drive delta feed; folders themselves ignored). Event fields `kind` and `folder` (`""` = library root, absent = unknown); `change` stays `changed`/`deleted`. `created` is derived from the creation time: a file moved in from elsewhere, or created before the trigger was enabled, is `modified`; one created and edited between two polls is one `created`. SharePoint omits the name of a deleted file, so do not combine `kind: deleted` with `name`. A renamed folder stops matching until the trigger is updated. The editor's **Choose…** button (`GET /m365/browse/*`) picks site, library and folder; the user's own changes are ignored unless `include_own` |

How it works: the worker declares what its enabled workflows need (`PUT /internal/m365/triggers`, table
`m365_wants`); the gateway's poller (`m365_poller.py`, every `[m365] poll_interval_s`, default 300, range
60-3600) asks Graph on behalf of those users only and puts events in the event queue
(`docs/event-queue.md`), deduplicated by key. Outbound calls only: no public endpoint, nothing to
renew. Rules: the first pass of a user records "now" (old mail never triggers; cursors are dropped on
disconnect/disable so a reconnect also restarts from "now"); mail uses a timestamp cursor plus a seen-set
(a 30-minute look-back catches late-synced mail); calendar fires at the first poll where `start - now <= minutes_before`
(never early, up to one interval late); at most 25 mails per user per pass (the rest next pass). Needs the connector
on, the user connected, an active account and BOTH `can_m365` and `can_workflows`. Events carry metadata only
(never bodies or previews); subject/sender/title are third-party text, so workflows must treat them as data and
fetch the body with `m365_mail read`. Unattended runs write only with scheduled YOLO or the workflow's "Automatic execution" (see Approval above). A user's worker is woken only when there is an event to deliver.

## 5. Errors

| Code / text | Meaning |
|---|---|
| `feature_disabled` (403) | the user's group lacks `can_m365` |
| `not_connected` (409) | user never connected, or the grant was revoked/expired → reconnect |
| `write_disabled` / `write_not_granted` (403) | admin has writing off / user must reconnect |
| `m365_not_enabled` (404) | connector off in Admin |
| 413 / 409 on `sp_read` / `sp_upload` | file above the limit / name already exists |
| 429/502/503/504 from Graph | reads are retried up to twice, honouring `Retry-After` within 15 s in total; writes never |
| `m365_unavailable` (503) | Graph or the sign-in service did not answer. Never sent as 502/504: an edge proxy (Cloudflare) replaces the body of those and the user would see a bare "Error 502" |
| `m365_browse_denied` / `m365_busy` / `m365_browse_failed` | library picker: no access or reconnect / throttled / other. The dialog shows Microsoft's `request-id`; the gateway log has it with the status and Graph error code |

## 5b. Admin setup wizard

Admin > Company > Microsoft 365 is a 5-step wizard, like Identity (Entra ID): register the
app (copy the Redirect URI), credentials (tenant, client ID, secret), features (writing and
packs), permissions (exact list to grant, then "Connect my account"), activate. Each step has
real checks (`POST /admin/m365/check` returns `checks`: config, secret, redirect, consent).
`consent` compares the scopes Microsoft granted to the ADMIN's own connection with what the
configuration requests, so a missing grant (or a pack enabled after connecting) is named
before users hit it. Enabling is blocked until config, secret and redirect are OK.

## 6. First-real-tenant checklist

- [ ] Check configuration shows tenant, secret and token OK.
- [ ] A user connects; status shows their UPN; refresh token row exists encrypted (`m365_tokens`).
- [ ] `mail_search` / `mail_read` / `cal_list` / `sp_search` / `sp_read` return real data.
- [ ] Revoke the app for the user in Microsoft → next call answers `not_connected`.
- [ ] Enable writing, reconnect; `draft`, then `send` to yourself with the card; decline once.
- [ ] Folders: `folders` lists the tree; `search` with `folder=trash` and a custom folder id; `attachment` reads a PDF; `forward` shows the original in the card.
- [ ] Teams: grant admin consent, enable the pack, reconnect; `chats`/`messages`/`channel_messages` return data; `send_chat` to yourself (card shows members), decline once; `send_direct` to a colleague with no chat yet, then again (same chat is reused); `pack_disabled` before enabling.
- [ ] `cal_create` with an attendee sends an invite; `cal_delete` shows the event first.
- [ ] SharePoint: `mkdir`/`rename`/`move`/`copy` refuse existing names; `delete` lands in the recycle bin; `share_link` default is organization-only, `anonymous` shows the warning card; a >4 MB `upload` succeeds via session; `drive_id=me` lists OneDrive.
- [ ] Lists (enable pack `lists`, reconnect): `list_items` with a `filter`; `item_update` card shows before → after. Excel: `read`, then `write` and `add_rows` on a test workbook (not verified: Graph workbook sessions on large files).
- [ ] Productivity: batch `move` of 3 mails shows ONE card; `delete` lands in Deleted Items; `auto_reply` with `audience=all` shows the external warning; `find_times`/`free_busy` for a colleague (needs `Calendars.Read.Shared`); `respond` notifies the organizer; `flag` with a `due` date and `importance` show in Outlook; `create_folder` + `create_rule` move a test mail, then `delete_rule` (pack `mailbox`); To Do/Planner create + complete; Planner: create in a named bucket with an assignee, change priority/progress, tick a checklist item; `transcript` of a meeting you organized with transcription on (not verified: Graph only exposes transcripts to the organizer).
- [ ] `sp_upload` refuses an existing name; succeeds with `overwrite`.
- [ ] Library picker: **Choose…** lists sites on opening (followed sites + Microsoft Search `contentclass:STS_Site`, not verified), a name search and a pasted SharePoint link find the site.
- [ ] Disable the user → token row gone; the worker gets 403.
- [ ] Workflow trigger: enable a workflow with `{type: m365, event: mail.received}`, send yourself a mail, it runs
      within `poll_interval_s`; a mail sent BEFORE enabling does not run it.
- [ ] `mail.sent`: send yourself an approved mail → one event with `to` (no body); `teams.message`: pack on, post from ANOTHER account in the named chat → one event (`mentions_me` when @mentioned), your own post does not fire; same message id in two chats must not collide; `file.changed`: edit a file as another user → `changed`, delete → `deleted`, your own edit ignored (not verified: delta latency, `token=latest` behaviour per library type, channel message ordering).
- [ ] `calendar.upcoming` with `minutes_before: 10` on a meeting 12 minutes away fires at the next poll after the
      10-minute mark, once; cancelled/all-day events never fire.
- [ ] Disconnect Microsoft 365, reconnect: no replay of mail received meanwhile.
- [ ] Check scope strings stored in `m365_tokens.scopes` (URL-prefixed vs bare) — `has_scope` accepts both.

## 7. Tests

`cd server && uv run pytest tests/test_m365.py tests/test_m365_ops.py tests/test_m365_poller.py -q` ·
`cd worker && uv run pytest tests/test_m365_tools.py -q` ·
`cd core && uv run pytest tests/test_nexus_kb_coverage.py -q` · `cd web && npx tsc --noEmit && npm run test:i18n`
